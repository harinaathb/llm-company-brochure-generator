#!/usr/bin/env python3

import json
import threading
import webbrowser
from pathlib import Path
from urllib.parse import urljoin, urlparse

import requests
import uvicorn
from bs4 import BeautifulSoup
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse
from openai import OpenAI
from pydantic import BaseModel


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

PROVIDERS = {
    "openai": {
        "base_url": None,  # default OpenAI endpoint
        "models": ["gpt-5-nano", "gpt-5-mini", "gpt-5", "gpt-4.1-mini", "gpt-4o-mini"],
    },
    "gemini": {
        # Gemini exposes an OpenAI-compatible endpoint, so one client covers both
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai/",
        "models": ["gemini-2.5-flash", "gemini-2.5-pro", "gemini-3.5-flash-lite"],
    },
}

MAX_PROMPT_CHARS = 5_000   # total characters sent to the LLM for the brochure
MAX_PAGE_CHARS = 2_000     # characters kept from each scraped page
FRONTEND_FILE = Path(__file__).with_name("index.html")

# Standard headers to fetch a website
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/117.0.0.0 Safari/537.36"
    )
}


# ---------------------------------------------------------------------------
# Scraper
# ---------------------------------------------------------------------------

def fetch_website_contents(url):
    """
    Return the title and contents of the website at the given url;
    truncate to 2,000 characters as a sensible limit
    """
    response = requests.get(url, headers=HEADERS, timeout=15)
    response.raise_for_status()
    soup = BeautifulSoup(response.content, "html.parser")
    title = soup.title.string.strip() if soup.title and soup.title.string else "No title found"
    if soup.body:
        for irrelevant in soup.body(["script", "style", "img", "input", "svg", "noscript"]):
            irrelevant.decompose()
        text = soup.body.get_text(separator="\n", strip=True)
    else:
        text = ""
    return (title + "\n\n" + text)[:MAX_PAGE_CHARS]


def fetch_website_links(url):
    """
    Return the unique, crawlable links on the website at the given url.
    (Parsed separately from fetch_website_contents to keep the code simple.)
    """
    response = requests.get(url, headers=HEADERS, timeout=15)
    response.raise_for_status()
    soup = BeautifulSoup(response.content, "html.parser")
    seen = set()
    result = []
    for tag in soup.find_all("a"):
        href = (tag.get("href") or "").strip()
        if not href or href.startswith(("#", "mailto:", "tel:", "javascript:")):
            continue
        if href not in seen:
            seen.add(href)
            result.append(href)
    return result


# ---------------------------------------------------------------------------
# Prompts
# ---------------------------------------------------------------------------

LINK_SYSTEM_PROMPT = """
You are provided with a list of links found on a webpage.
You are able to decide which of the links would be most relevant to include in a brochure about the company,
such as links to an About page, or a Company page, or Careers/Jobs pages.
You should respond in JSON as in this example:

{
    "links": [
        {"type": "about page", "url": "https://full.url/goes/here/about"},
        {"type": "careers page", "url": "https://another.full.url/careers"}
    ]
}
"""

BROCHURE_SYSTEM_PROMPTS = {
    "professional": """
You are an assistant that analyzes the contents of several relevant pages from a company website
and creates a short brochure about the company for prospective customers, investors and recruits.
Respond in markdown without code blocks.
Include details of company culture, customers, careers/jobs, all the possible links in that page and make sure you generate more content with the information. This brochure will be delivered to investors, so make sure it satisfies their expectations.
""",
    "humorous": """
You are an assistant that analyzes the contents of several relevant pages from a company website
and creates a short, humorous, entertaining, witty brochure about the company for prospective customers, investors and recruits.
Respond in markdown without code blocks.
Include details of company culture, customers and careers/jobs if you have the information.
""",
}


# ---------------------------------------------------------------------------
# Core logic
# ---------------------------------------------------------------------------

def build_client(provider, api_key):
    """OpenAI-compatible client for either provider, using the user's own key."""
    return OpenAI(api_key=api_key, base_url=PROVIDERS[provider]["base_url"])


def select_relevant_links(client, model, url):
    """Step 1: ask the LLM which links belong in a brochure (JSON mode)."""
    try:
        links = fetch_website_links(url)
    except requests.RequestException:
        return {"links": []}

    if not links:
        return {"links": []}

    user_prompt = f"""
Here is the list of links on the website {url} -
Please decide which of these are relevant web links for a brochure about the company,
respond with the full https URL in JSON format.
Do not include Terms of Service, Privacy, email links.

Links (some might be relative links):

""" + "\n".join(links[:150])

    response = client.chat.completions.create(
        model=model,
        messages=[
            {"role": "system", "content": LINK_SYSTEM_PROMPT},
            {"role": "user", "content": user_prompt},
        ],
        response_format={"type": "json_object"},
    )
    raw = (response.choices[0].message.content or "").strip()
    if raw.startswith("```"):
        raw = raw.strip("`").removeprefix("json").strip()
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return {"links": []}
    if not isinstance(data, dict) or not isinstance(data.get("links"), list):
        return {"links": []}
    data["links"] = [item for item in data["links"] if isinstance(item, dict)]
    return data


def prepare_brochure_prompt(client, model, company_name, url):
    """
    Scrape the landing page and the relevant pages.
    Yields status events as it goes, then one final {"type": "prompt", ...} event.
    """
    yield {"type": "status", "stage": "landing", "message": "Reading the landing page"}
    try:
        contents = fetch_website_contents(url)
    except requests.RequestException as e:
        raise RuntimeError(f"Couldn't open {url}. Check the address and try again. ({e})")

    yield {"type": "status", "stage": "pick", "message": "Choosing the pages worth including"}
    relevant_links = select_relevant_links(client, model, url)
    count = len(relevant_links["links"])
    yield {"type": "status", "stage": "pick", "message": f"Found {count} relevant page{'s' if count != 1 else ''}"}

    body = f"## Landing Page:\n\n{contents}\n## Relevant Links:\n"
    for link in relevant_links["links"]:
        if len(body) >= MAX_PROMPT_CHARS:
            break
        label = link.get("type") or "page"
        full_url = urljoin(url, link.get("url") or "")  # safety net for relative links
        if urlparse(full_url).scheme not in ("http", "https"):
            continue
        yield {"type": "status", "stage": "pages", "message": f"Reading the {label}"}
        try:
            page_text = fetch_website_contents(full_url)
        except requests.RequestException:
            continue  # skip pages that fail to load
        body += f"\n\n### Link: {label}\n{page_text}"

    user_prompt = f"""
You are looking at a company called: {company_name}
Here are the contents of its landing page and other relevant pages;
use this information to build a short brochure of the company in markdown without code blocks.\n\n
""" + body

    yield {"type": "prompt", "prompt": user_prompt[:MAX_PROMPT_CHARS]}


def sse(payload):
    """Format one Server-Sent Event."""
    return f"data: {json.dumps(payload)}\n\n"


def brochure_event_stream(req):
    """Generator of SSE events: status... -> token... -> done (or error)."""
    try:
        client = build_client(req.provider, req.api_key.strip())

        prompt = ""
        for event in prepare_brochure_prompt(client, req.model, req.company_name, req.url):
            if event["type"] == "prompt":
                prompt = event["prompt"]
            else:
                yield sse(event)

        yield sse({"type": "status", "stage": "write", "message": "Writing the brochure"})

        stream = client.chat.completions.create(
            model=req.model,
            messages=[
                {"role": "system", "content": BROCHURE_SYSTEM_PROMPTS[req.tone]},
                {"role": "user", "content": prompt},
            ],
            stream=True,
        )
        for chunk in stream:
            if not chunk.choices:
                continue
            piece = chunk.choices[0].delta.content or ""
            if piece:
                yield sse({"type": "token", "content": piece})

        yield sse({"type": "done"})

    except Exception as e:  # bad key, bad model, bad URL... all shown in the UI
        yield sse({"type": "error", "message": str(e)})


# ---------------------------------------------------------------------------
# Web app
# ---------------------------------------------------------------------------

class BrochureRequest(BaseModel):
    provider: str                 # "openai" or "gemini"
    api_key: str
    model: str
    company_name: str
    url: str
    tone: str = "professional"    # "professional" or "humorous"


app = FastAPI(title="Brochure Generator")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # lets you also open index.html straight from disk
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/")
def serve_frontend():
    if not FRONTEND_FILE.exists():
        return {"error": "index.html not found next to brochure_generator.py"}
    return FileResponse(FRONTEND_FILE)


@app.get("/api/providers")
def list_providers():
    """Providers and suggested models, used to fill the UI dropdown."""
    return {name: cfg["models"] for name, cfg in PROVIDERS.items()}


@app.post("/api/brochure/stream")
def stream_brochure(req: BrochureRequest):
    def failure(message):
        return StreamingResponse(
            iter([sse({"type": "error", "message": message})]),
            media_type="text/event-stream",
        )

    if req.provider not in PROVIDERS:
        return failure("Choose OpenAI or Gemini as the provider.")
    if req.tone not in BROCHURE_SYSTEM_PROMPTS:
        return failure("Tone must be professional or humorous.")
    if not req.api_key.strip() or not req.model.strip():
        return failure("An API key and a model are required.")
    if not req.company_name.strip():
        return failure("Company name is required.")
    if urlparse(req.url).scheme not in ("http", "https"):
        return failure("The website address must start with http:// or https://")

    return StreamingResponse(
        brochure_event_stream(req),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",  # stop proxies buffering, so tokens arrive live
        },
    )


if __name__ == "__main__":
    host, port = "127.0.0.1", 8000
    threading.Timer(1.2, lambda: webbrowser.open(f"http://{host}:{port}")).start()
    uvicorn.run(app, host=host, port=port)
