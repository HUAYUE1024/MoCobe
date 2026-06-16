"""
Web Search Plugin - Search the web and fetch page content.
Uses multiple search backends with fallback.
"""
import re
import json
import logging
from typing import Any

import httpx

from core.plugin_system import PluginBase, PluginMeta
from core.sandbox import validate_url

logger = logging.getLogger(__name__)


class WebSearchPlugin(PluginBase):
    """Search the web using multiple search engines."""

    @classmethod
    def meta(cls) -> PluginMeta:
        return PluginMeta(
            name="web_search",
            version="1.0.0",
            description="Search the web using DuckDuckGo and return structured results",
            plugin_type="tool",
            category="web",
            tags=["search", "web", "internet", "information"],
        )

    @classmethod
    def schema(cls) -> dict:
        return {
            "type": "function",
            "function": {
                "name": "web_search",
                "description": "Search the web for information. Returns titles, URLs, and snippets from search results.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "query": {
                            "type": "string",
                            "description": "The search query",
                        },
                        "max_results": {
                            "type": "integer",
                            "description": "Maximum number of results to return (default: 5)",
                            "default": 5,
                        },
                        "region": {
                            "type": "string",
                            "description": "Search region, e.g. 'wt-wt' for worldwide, 'cn-zh' for China",
                            "default": "wt-wt",
                        },
                    },
                    "required": ["query"],
                },
            },
        }

    def execute(self, **kwargs) -> dict:
        query = kwargs.get("query", "")
        max_results = kwargs.get("max_results", 5)
        region = kwargs.get("region", "wt-wt")

        if not query:
            return {"success": False, "error": "No search query provided"}

        try:
            results = self._search_ddg(query, max_results, region)
            return {
                "success": True,
                "query": query,
                "results": results,
                "total": len(results),
            }
        except Exception as e:
            logger.error(f"Web search error: {e}")
            return {"success": False, "error": str(e)}

    def _search_ddg(self, query: str, max_results: int, region: str) -> list[dict]:
        """Search using DuckDuckGo HTML API."""
        url = "https://html.duckduckgo.com/html/"
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        }
        data = {"q": query, "kl": region}

        with httpx.Client(timeout=15, follow_redirects=True) as client:
            resp = client.post(url, data=data, headers=headers)
            resp.raise_for_status()

        results = []
        # Parse HTML results
        # Pattern for DuckDuckGo HTML results
        result_pattern = re.compile(
            r'<a[^>]+class="result__a"[^>]+href="([^"]+)"[^>]*>(.*?)</a>.*?'
            r'<a[^>]+class="result__snippet"[^>]*>(.*?)</a>',
            re.DOTALL
        )

        for match in result_pattern.finditer(resp.text):
            href, title, snippet = match.groups()
            # Clean HTML tags
            title = re.sub(r'<[^>]+>', '', title).strip()
            snippet = re.sub(r'<[^>]+>', '', snippet).strip()

            # Decode DuckDuckGo redirect URL
            if "uddg=" in href:
                import urllib.parse
                href_match = re.search(r'uddg=([^&]+)', href)
                if href_match:
                    href = urllib.parse.unquote(href_match.group(1))

            results.append({
                "title": title,
                "url": href,
                "snippet": snippet,
            })

            if len(results) >= max_results:
                break

        return results


class WebFetchPlugin(PluginBase):
    """Fetch and extract content from web pages."""

    @classmethod
    def meta(cls) -> PluginMeta:
        return PluginMeta(
            name="web_fetch",
            version="1.0.0",
            description="Fetch web page content and extract text, links, and metadata",
            plugin_type="tool",
            category="web",
            tags=["fetch", "web", "page", "content", "scrape"],
        )

    @classmethod
    def schema(cls) -> dict:
        return {
            "type": "function",
            "function": {
                "name": "web_fetch",
                "description": "Fetch a web page and extract its text content. Useful for reading articles, documentation, and other web content.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "url": {
                            "type": "string",
                            "description": "The URL to fetch",
                        },
                        "max_length": {
                            "type": "integer",
                            "description": "Maximum content length in characters (default: 10000)",
                            "default": 10000,
                        },
                        "extract_mode": {
                            "type": "string",
                            "enum": ["text", "links", "all"],
                            "description": "Content extraction mode (default: text)",
                            "default": "text",
                        },
                    },
                    "required": ["url"],
                },
            },
        }

    def execute(self, **kwargs) -> dict:
        url = kwargs.get("url", "")
        max_length = kwargs.get("max_length", 10000)
        extract_mode = kwargs.get("extract_mode", "text")

        if not url:
            return {"success": False, "error": "No URL provided"}

        if not url.startswith(("http://", "https://")):
            url = "https://" + url

        # Block internal network access
        if not validate_url(url):
            return {"success": False, "error": f"安全限制: 禁止访问内部地址 {url}"}

        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        }

        try:
            with httpx.Client(timeout=20, follow_redirects=True) as client:
                resp = client.get(url, headers=headers)
                resp.raise_for_status()

            content_type = resp.headers.get("content-type", "")

            # Handle non-HTML content
            if "application/json" in content_type:
                try:
                    data = resp.json()
                    return {
                        "success": True,
                        "url": str(resp.url),
                        "content": json.dumps(data, ensure_ascii=False, indent=2)[:max_length],
                        "content_type": "json",
                    }
                except json.JSONDecodeError:
                    pass

            # Extract text from HTML
            text = self._extract_text(resp.text)

            result = {
                "success": True,
                "url": str(resp.url),
                "title": self._extract_title(resp.text),
                "content": text[:max_length],
                "content_type": "html",
                "status_code": resp.status_code,
            }

            if extract_mode in ("links", "all"):
                result["links"] = self._extract_links(resp.text, str(resp.url))[:50]

            return result

        except httpx.TimeoutException:
            return {"success": False, "error": f"Request timed out for {url}"}
        except httpx.HTTPStatusError as e:
            return {"success": False, "error": f"HTTP {e.response.status_code} for {url}"}
        except Exception as e:
            return {"success": False, "error": str(e)}

    @staticmethod
    def _extract_text(html: str) -> str:
        """Extract readable text from HTML."""
        # Remove script and style elements
        html = re.sub(r'<script[^>]*>.*?</script>', '', html, flags=re.DOTALL | re.IGNORECASE)
        html = re.sub(r'<style[^>]*>.*?</style>', '', html, flags=re.DOTALL | re.IGNORECASE)
        html = re.sub(r'<nav[^>]*>.*?</nav>', '', html, flags=re.DOTALL | re.IGNORECASE)
        html = re.sub(r'<footer[^>]*>.*?</footer>', '', html, flags=re.DOTALL | re.IGNORECASE)
        html = re.sub(r'<header[^>]*>.*?</header>', '', html, flags=re.DOTALL | re.IGNORECASE)

        # Add newlines for block elements
        html = re.sub(r'<(br|p|div|h[1-6]|li|tr|blockquote)[^>]*/?>', '\n', html, flags=re.IGNORECASE)

        # Remove remaining HTML tags
        text = re.sub(r'<[^>]+>', '', html)

        # Decode HTML entities
        text = text.replace('&amp;', '&').replace('&lt;', '<').replace('&gt;', '>')
        text = text.replace('&quot;', '"').replace('&#39;', "'").replace('&nbsp;', ' ')

        # Clean up whitespace
        lines = [line.strip() for line in text.split('\n')]
        lines = [line for line in lines if line]
        return '\n'.join(lines)

    @staticmethod
    def _extract_title(html: str) -> str:
        match = re.search(r'<title[^>]*>(.*?)</title>', html, re.DOTALL | re.IGNORECASE)
        return match.group(1).strip() if match else ""

    @staticmethod
    def _extract_links(html: str, base_url: str) -> list[dict]:
        links = []
        for match in re.finditer(r'<a[^>]+href="([^"]+)"[^>]*>(.*?)</a>', html, re.DOTALL | re.IGNORECASE):
            href, text = match.groups()
            text = re.sub(r'<[^>]+>', '', text).strip()
            if href.startswith("//"):
                href = "https:" + href
            elif href.startswith("/"):
                from urllib.parse import urlparse
                parsed = urlparse(base_url)
                href = f"{parsed.scheme}://{parsed.netloc}{href}"
            if text and href.startswith("http"):
                links.append({"text": text[:100], "url": href})
        return links
