"""
VERTEX AI TRADER - Multi-Provider LLM Router
Routes across free cloud LLMs with automatic failover and self-healing
"""
import asyncio
import json
import time
import logging
from typing import Optional, Dict, Any, List
from dataclasses import dataclass, field
import httpx
try:
    import google.generativeai as genai
    HAS_GOOGLE = True
except ImportError:
    HAS_GOOGLE = False
    genai = None

from config import LLM_PROVIDERS, LLMProvider, TRADING_SYSTEM_PROMPT

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("LLMRouter")

@dataclass
class RateLimitTracker:
    requests_this_minute: int = 0
    requests_today: int = 0
    minute_window_start: float = field(default_factory=time.time)
    day_window_start: float = field(default_factory=time.time)
    backoff_until: float = 0.0
    consecutive_errors: int = 0

    def is_rate_limited(self) -> bool:
        now = time.time()
        if now - self.minute_window_start >= 60:
            self.requests_this_minute = 0
            self.minute_window_start = now
        if now - self.day_window_start >= 86400:
            self.requests_today = 0
            self.day_window_start = now
        return now < self.backoff_until

    def can_request(self, provider: LLMProvider) -> bool:
        if self.is_rate_limited():
            return False
        if self.requests_this_minute >= provider.rpm:
            return False
        if self.requests_today >= provider.rpd:
            return False
        return True

    def record_request(self):
        self.requests_this_minute += 1
        self.requests_today += 1
        self.consecutive_errors = 0

    def record_error(self):
        self.consecutive_errors += 1
        self.backoff_until = time.time() + min(2 ** self.consecutive_errors, 120)

class LLMRouter:
    """
    Intelligent multi-provider LLM router:
    - Priority-based routing with automatic failover
    - Self-healing: tests providers on startup, retries disabled providers
    - Supports Groq, Google, Cerebras, Together.ai, OpenRouter
    """
    def __init__(self):
        self.providers = sorted(LLM_PROVIDERS, key=lambda p: p.priority)
        self.rate_trackers: Dict[str, RateLimitTracker] = {p.name: RateLimitTracker() for p in self.providers}
        self.clients: Dict[str, Any] = {}
        self.request_count = 0
        self.success_count = 0
        self.failure_count = 0
        self.last_provider_used: Optional[str] = None
        self._provider_health: Dict[str, Dict] = {}
        self._init_clients()
        try:
            asyncio.get_event_loop().call_soon(asyncio.create_task, self._health_check_all())
        except Exception:
            pass

    def _log_healing(self, provider: str, issue: str, fix: str, success: bool):
        logger.info(f"[LLM-HEAL] {provider}: {issue} -> {fix} (ok={success})")

    async def _health_check_all(self):
        logger.info("[LLM-HEAL] Testing all providers...")
        for p in self.providers:
            ok = await self._test_provider(p)
            self._provider_health[p.name] = {'status': 'ok' if ok else 'disabled', 'last_test': time.time(), 'error': ''}
            if not ok:
                p.enabled = False
                self._log_healing(p.name, "health check failed", "auto-disabled", False)
        healthy = sum(1 for p in self.providers if p.enabled)
        logger.info(f"[LLM-HEAL] {healthy}/{len(self.providers)} providers healthy.")

    async def _test_provider(self, provider: LLMProvider) -> bool:
        if not provider.api_key or not provider.api_key.strip():
            return False
        if provider.api_key.strip() in ('', 'YOUR_API_KEY', 'your-api-key', 'sk-...'):
            return False
        try:
            if provider.name == "google_gemini":
                if not HAS_GOOGLE or not genai:
                    return False
                model = genai.GenerativeModel(provider.model)
                response = await model.generate_content_async(
                    "Say OK.",
                    generation_config=genai.types.GenerationConfig(max_output_tokens=10)
                )
                return bool(response.text and 'OK' in response.text)
            else:
                async with httpx.AsyncClient(timeout=10.0) as client:
                    resp = await client.post(
                        f"{provider.base_url}/chat/completions",
                        json={"model": provider.model, "messages": [{"role": "user", "content": "Say OK."}], "max_tokens": 10},
                        headers={"Authorization": f"Bearer {provider.api_key}", "Content-Type": "application/json"}
                    )
                    if resp.status_code == 429:
                        self.rate_trackers[provider.name].record_error()
                        return True
                    if resp.status_code >= 400:
                        err_text = resp.text.lower()
                        if "invalid" in err_text or "unauthorized" in err_text or "key" in err_text:
                            return False
                        return True
                    return True
        except Exception as e:
            err = str(e).lower()
            if "connection" in err or "timeout" in err:
                return True  # transient
            return False

    async def _retry_disabled_providers(self):
        while True:
            await asyncio.sleep(300)
            for provider in self.providers:
                health = self._provider_health.get(provider.name, {})
                if health.get('status') == 'disabled':
                    ok = await self._test_provider(provider)
                    if ok:
                        provider.enabled = True
                        health['status'] = 'ok'
                        self._log_healing(provider.name, "was disabled", "recovered", True)

    def _init_clients(self):
        for p in self.providers:
            try:
                if p.name == "google_gemini" and p.api_key and HAS_GOOGLE:
                    genai.configure(api_key=p.api_key)
                    self.clients[p.name] = genai
            except Exception as e:
                logger.warning(f"Client init failed for {p.name}: {e}")

    def get_stats(self) -> Dict[str, Any]:
        return {
            "total_requests": self.request_count,
            "total_success": self.success_count,
            "total_failures": self.failure_count,
            "last_provider": self.last_provider_used,
            "provider_status": {
                p.name: {
                    "available": p.enabled and self.rate_trackers[p.name].can_request(p),
                    "enabled": p.enabled,
                    "health": self._provider_health.get(p.name, {}).get('status', 'unknown'),
                    "requests_today": self.rate_trackers[p.name].requests_today,
                }
                for p in self.providers
            }
        }

    def get_best_available_provider(self) -> Optional[LLMProvider]:
        for p in self.providers:
            health = self._provider_health.get(p.name, {})
            if health.get('status') == 'disabled':
                continue
            if p.enabled and self.rate_trackers[p.name].can_request(p):
                return p
        return None

    async def _call_google(self, provider: LLMProvider, messages: List[Dict], temperature: float = 0.3, max_tokens: int = 2000) -> Optional[str]:
        if not HAS_GOOGLE or not genai or not provider.api_key:
            return None
        try:
            model = genai.GenerativeModel(provider.model)
            prompt = ""
            for msg in messages:
                role = msg.get("role", "user")
                content = msg.get("content", "")
                if role == "system":
                    prompt += f"SYSTEM: {content}\n\n"
                elif role == "user":
                    prompt += f"USER: {content}\n"
                elif role == "assistant":
                    prompt += f"ASSISTANT: {content}\n"
            prompt += "ASSISTANT: "
            response = await model.generate_content_async(
                prompt,
                generation_config=genai.types.GenerationConfig(temperature=temperature, max_output_tokens=max_tokens)
            )
            return response.text if response.text else None
        except Exception as e:
            logger.warning(f"Google AI error: {e}")
            return None

    async def _call_openai_compatible(self, provider: LLMProvider, messages: List[Dict], temperature: float = 0.3, max_tokens: int = 2000) -> Optional[str]:
        if not provider.api_key or not provider.api_key.strip():
            return None
        try:
            filtered_messages = [m for m in messages if m.get("content")]
            if not any(m.get("role") == "system" for m in filtered_messages):
                filtered_messages.insert(0, {"role": "system", "content": TRADING_SYSTEM_PROMPT})
            async with httpx.AsyncClient(timeout=60.0) as client:
                resp = await client.post(
                    f"{provider.base_url}/chat/completions",
                    json={"model": provider.model, "messages": filtered_messages, "temperature": temperature, "max_tokens": max_tokens},
                    headers={"Authorization": f"Bearer {provider.api_key}", "Content-Type": "application/json"}
                )
                if resp.status_code == 429:
                    self.rate_trackers[provider.name].record_error()
                    logger.warning(f"{provider.name} rate limited")
                    return None
                if resp.status_code >= 400:
                    logger.warning(f"{provider.name} HTTP {resp.status_code}: {resp.text[:300]}")
                    if resp.status_code in (401, 403):
                        self._provider_health[provider.name] = {'status': 'disabled', 'last_test': time.time(), 'error': 'auth_failed'}
                        provider.enabled = False
                    return None
                data = resp.json()
                return (data.get("choices") or [{}])[0].get("message", {}).get("content", "")
        except Exception as e:
            logger.warning(f"{provider.name} call error: {e}")
            return None

    async def chat(self, messages: List[Dict], temperature: float = 0.3, max_tokens: int = 2000) -> Optional[str]:
        """Route chat request to best available provider with automatic failover"""
        self.request_count += 1
        provider = self.get_best_available_provider()
        if not provider:
            self.failure_count += 1
            logger.error("ALL LLM PROVIDERS UNAVAILABLE")
            return None

        self.last_provider_used = provider.name
        self.rate_trackers[provider.name].record_request()
        self.request_count += 1

        result = None
        if provider.name == "google_gemini":
            result = await self._call_google(provider, messages, temperature, max_tokens)
        else:
            result = await self._call_openai_compatible(provider, messages, temperature, max_tokens)

        if result:
            self.success_count += 1
            self.last_provider_used = provider.name
            logger.info(f"[LLM] {provider.name} responded ({len(result)} chars)")
            return result

        self.failure_count += 1
        self.rate_trackers[provider.name].record_error()
        # Auto-failover: try next provider immediately
        logger.warning(f"[LLM] {provider.name} failed, retrying with next provider...")
        for fallback in self.providers:
            if fallback.name == provider.name:
                continue
            if fallback.enabled and self.rate_trackers[fallback.name].can_request(fallback):
                self.rate_trackers[fallback.name].record_request()
                if fallback.name == "google_gemini":
                    result = await self._call_google(fallback, messages, temperature, max_tokens)
                else:
                    result = await self._call_openai_compatible(fallback, messages, temperature, max_tokens)
                if result:
                    self.success_count += 1
                    self.last_provider_used = fallback.name
                    return result
        return None

    async def chat_json(self, messages: List[Dict], temperature: float = 0.2, max_tokens: int = 2000) -> Optional[Dict]:
        """Chat that expects JSON response, with validation"""
        messages.append({"role": "system", "content": "Respond ONLY with valid JSON. No markdown, no explanations, no preamble. If you cannot respond with JSON, use: {\"error\": \"cannot_parse\"}"})
        text = await self.chat(messages, temperature=temperature, max_tokens=max_tokens)
        if not text:
            return None
        try:
            # Try to extract JSON from markdown code blocks
            if "```json" in text:
                text = text.split("```json")[1].split("```")[0].strip()
            elif "```" in text:
                text = text.split("```")[1].split("```")[0].strip()
            return json.loads(text)
        except Exception:
            return None

# Global instance
llm_router = LLMRouter()
asyncio.get_event_loop().call_soon(asyncio.create_task, llm_router._retry_disabled_providers())
