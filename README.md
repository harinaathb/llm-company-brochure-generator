# Brochure Studio — LLM Company Brochure Generator

![Python](https://img.shields.io/badge/Python-3.10+-3776AB?style=flat-square&logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?style=flat-square&logo=fastapi&logoColor=white)
![Uvicorn](https://img.shields.io/badge/Uvicorn-ASGI-2C3E50?style=flat-square)
![OpenAI](https://img.shields.io/badge/OpenAI-API-412991?style=flat-square&logo=openai&logoColor=white)
![Gemini](https://img.shields.io/badge/Google-Gemini-4285F4?style=flat-square&logo=google&logoColor=white)

A web application that scrapes a company's website, uses an LLM to select the most relevant subpages (such as About, Company, and Careers), and streams a formatted company brochure in real time over Server-Sent Events (SSE). Supports both **OpenAI** and **Google Gemini** using your own API key.

## What Makes It Different

Instead of summarizing only a single URL or making you wait for a full response, Brochure Studio runs a transparent multi-stage pipeline right in your browser.

| Idea | What it means |
| :--- | :--- |
| **Two-pass scraping** | Reads the landing page first, then asks the LLM (in JSON mode) which linked pages are worth reading for a brochure. |
| **Live SSE streaming** | Streams stage-by-stage progress (`landing` -> `pick` -> `pages` -> `write`) followed by live Markdown tokens as the model writes. |
| **Provider flexibility** | Works with OpenAI and Google Gemini (via Gemini's OpenAI-compatible endpoint), plus custom model names. |
| **No key persistence** | Your API key is sent only to your local FastAPI server per request and is never stored on disk. |

## Core Features

### 1. Website Scraper & Smart Link Selection

- Fetches the target landing page with `requests` and `BeautifulSoup` (`html.parser`), stripping `script`, `style`, `img`, `input`, `svg`, and `noscript` elements.
- Extracts unique, crawlable links (filtering out `#` anchors, `mailto:`, `tel:`, and `javascript:` links, capped at 150 links).
- Uses the selected LLM with `response_format={"type": "json_object"}` to identify relevant pages (About, Company, Careers/Jobs, etc.).
- Fetches those subpages (handling relative URLs via `urljoin` and skipping failed requests) up to `MAX_PROMPT_CHARS = 5,000` characters (`MAX_PAGE_CHARS = 2,000` per page).

### 2. Multi-Provider Streaming & Tones

- **OpenAI:** `gpt-5-nano`, `gpt-5-mini`, `gpt-5`, `gpt-4.1-mini`, `gpt-4o-mini`, or any custom model ID.
- **Google Gemini:** `gemini-2.5-flash`, `gemini-2.5-pro`, `gemini-3.5-flash-lite`, or any custom model ID via `https://generativelanguage.googleapis.com/v1beta/openai/`.
- **Two tones:**
  - **Professional** — geared toward prospective customers, investors, and recruits.
  - **Humorous** — witty, entertaining, and relaxed.

### 3. Brochure Studio UI

- Single-file frontend (`index.html`) served directly by FastAPI (or openable from disk via `file://`).
- Live sanitized Markdown rendering with `marked` and `DOMPurify`.
- 4-stage progress indicator, `Stop` button (`AbortController`) to cancel mid-stream, and GSAP animations (respecting `prefers-reduced-motion`).
- Export actions once generated: **Copy markdown**, **Download `.md`**, and **Print / PDF**.

## Architecture

```mermaid
flowchart TD
    UI["Browser UI (index.html)"] -->|"POST /api/brochure/stream (SSE)"| API["FastAPI Server (brochure_generator.py)"]

    API --> Scraper["Scraper (requests + BeautifulSoup)"]
    API --> Client["OpenAI-compatible Client"]

    Scraper -->|"GET landing & subpages"| Web["Target Company Website"]
    Client -->|"Link selection (JSON) + Brochure stream"| OpenAI["OpenAI API"]
    Client -->|"Link selection (JSON) + Brochure stream"| Gemini["Gemini OpenAI-compatible API"]
```

## Tech Stack

| Layer | Technology |
| :--- | :--- |
| Frontend | HTML, CSS, Vanilla JavaScript, Marked, DOMPurify, GSAP |
| Backend | Python, FastAPI, Uvicorn, Pydantic |
| Scraping | `requests`, `beautifulsoup4` |
| AI | `openai` Python SDK (OpenAI & Gemini OpenAI-compatible endpoint) |

## Repository Structure

```text
llm-company-brochure-generator/
|-- brochure_generator.py   # FastAPI app, scraper, LLM pipeline, and SSE streaming
|-- index.html              # Brochure Studio frontend UI
|-- .gitignore
+-- README.md
```

## Getting Started

### Prerequisites

- Python 3.10 or higher
- An **OpenAI** API key or a **Google Gemini** API key

### 1. Clone the repository

```bash
git clone https://github.com/harinaathb/llm-company-brochure-generator.git
cd llm-company-brochure-generator
```

### 2. Install dependencies

```bash
pip install fastapi uvicorn requests beautifulsoup4 openai pydantic
```

### 3. Run the application

```bash
python brochure_generator.py
```

The server starts on `http://127.0.0.1:8000` and automatically opens Brochure Studio in your default browser.

## API Reference

### Endpoints

| Method | Endpoint | Description |
| :-: | :--- | :--- |
| `GET` | `/` | Serves `index.html` |
| `GET` | `/api/providers` | Returns supported providers (`openai`, `gemini`) and suggested model lists |
| `POST` | `/api/brochure/stream` | Validates inputs and streams SSE events (`status`, `token`, `done`, `error`) |

### `POST /api/brochure/stream` Request Body

```json
{
  "provider": "openai",
  "api_key": "sk-...",
  "model": "gpt-4o-mini",
  "company_name": "Hugging Face",
  "url": "https://huggingface.co",
  "tone": "professional"
}
```

### SSE Event Payloads

- `{"type": "status", "stage": "landing" | "pick" | "pages" | "write", "message": "..."}`
- `{"type": "token", "content": "..."}`
- `{"type": "done"}`
- `{"type": "error", "message": "..."}`

## Security & Privacy Notes

- **API keys:** Keys are sent from your browser to the local FastAPI server (`127.0.0.1:8000`) in the request body and are never logged or stored.
- **XSS protection:** Streamed Markdown is converted with `marked` and sanitized with `DOMPurify` before being inserted into the DOM; external links are forced to open with `rel="noopener noreferrer"`.
- **CORS:** Configured with `allow_origins=["*"]` so `index.html` can also be opened directly from disk (`file://`) while connecting to the local server.

## Limitations

- Websites that rely heavily on client-side JavaScript rendering (SPAs) or block automated HTTP requests may return little or no text via `requests` + `BeautifulSoup`.
- Scraped content is capped at `MAX_PAGE_CHARS = 2,000` per page and `MAX_PROMPT_CHARS = 5,000` total to keep latency and token usage low.
- Link selection inspects up to 150 unique links from the landing page and relies on the model returning valid JSON.
- LLM-generated brochures can contain inaccuracies; review the output before publishing or sharing.

## Troubleshooting

| Problem | Solution |
| :--- | :--- |
| `ModuleNotFoundError: No module named 'openai'` | Install dependencies in the active Python environment: `pip install fastapi uvicorn requests beautifulsoup4 openai pydantic`. |
| Port `8000` already in use | Stop any existing process running on port `8000` before running `python brochure_generator.py`. |
| `Couldn't open <url>` | Verify the website URL starts with `http://` or `https://` and is reachable from your machine. |
| Model / auth error in UI | Check that your API key matches the selected provider and that your account has access to the chosen model. |

## License

No license file is currently included. Add one (for example MIT or Apache-2.0) before sharing or distributing modifications.
