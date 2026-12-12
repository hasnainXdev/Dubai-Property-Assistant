#!/usr/bin/env python3
"""Pre-flight demo check — run before recording to verify everything works."""

import asyncio
import os
import sys

# Load .env
from dotenv import load_dotenv
load_dotenv()

from config import get_settings
from config import Settings
Settings.__init_cache__ = {}
settings = get_settings()

import httpx


async def check_groq():
    """Test Groq API connectivity."""
    print("🔍 Testing Groq connectivity...")
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(
                f"{settings.llm.base_url}/models",
                headers={"Authorization": f"Bearer {settings.llm.api_key}"}
            )
        if resp.status_code == 200:
            models = [m["id"] for m in resp.json().get("data", [])]
            print(f"  ✅ Groq OK — {len(models)} models available")
            print(f"  📋 Current model: {settings.llm.model}")
            return True
        else:
            print(f"  ❌ Grok API error: {resp.status_code} — {resp.text}")
            return False
    except Exception as e:
        print(f"  ❌ Groq unreachable: {e}")
        return False


async def check_whatsapp():
    """Test WhatsApp token validity."""
    print("📱 Testing WhatsApp token...")
    if not settings.whatsapp.configured:
        print("  ⚠️  WhatsApp not configured")
        return True  # Not required for demo
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(
                f"https://graph.facebook.com/{settings.whatsapp.api_version}/{settings.whatsapp.phone_number_id}",
                headers={"Authorization": f"Bearer {settings.whatsapp.token}"},
                params={"fields": "id,verified_name,quality_rating"}
            )
        if resp.status_code == 200:
            data = resp.json()
            print(f"  ✅ WhatsApp OK — {data.get('verified_name')} ({data.get('quality_rating')})")
            return True
        else:
            print(f"  ❌ WhatsApp error: {resp.status_code} — {resp.text}")
            return False
    except Exception as e:
        print(f"  ❌ WhatsApp unreachable: {e}")
        return False


async def check_demo_mode():
    """Verify demo mode is active."""
    print("🎭 Checking demo mode...")
    if settings.demo.enabled:
        print(f"  ✅ Demo mode enabled")
        print(f"  📅 Calendar: {'demo' if settings.demo.calendar else 'live'}")
        print(f"  📧 Email: {'demo' if settings.demo.email else 'live'}")
        return True
    else:
        print("  ⚠️  Demo mode OFF — using live integrations")
        return True


async def check_db():
    """Test SQLite database."""
    print("💾 Testing database...")
    try:
        from services.conversation_store import get_store
        store = get_store()
        store.save_messages("preflight", [{"role": "user", "content": "test"}])
        msgs = store.load_messages("preflight")
        print(f"  ✅ SQLite OK — {len(msgs)} messages")
        return True
    except Exception as e:
        print(f"  ❌ Database error: {e}")
        return False


async def main():
    print("=" * 50)
    print("🎬 DEMO PRE-FLIGHT CHECK")
    print("=" * 50)
    print(f"Model: {settings.llm.model}")
    print(f"Base URL: {settings.llm.base_url}")
    print(f"Demo mode: {settings.demo.enabled}")
    print()

    checks = [
        ("Groq LLM", check_groq()),
        ("WhatsApp", check_whatsapp()),
        ("Demo mode", check_demo_mode()),
        ("Database", check_db()),
    ]

    results = []
    for name, coro in checks:
        ok = await coro
        results.append((name, ok))
        print()

    print("=" * 50)
    print("📋 SUMMARY")
    all_ok = True
    for name, ok in results:
        status = "✅ PASS" if ok else "❌ FAIL"
        print(f"  {status} — {name}")
        if not ok:
            all_ok = False

    if all_ok:
        print("\n🎉 ALL CHECKS PASSED — Ready for demo!")
        return 0
    else:
        print("\n⚠️  SOME CHECKS FAILED — Fix before demo")
        return 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))