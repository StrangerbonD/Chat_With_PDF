from __future__ import annotations

import asyncio
import logging
import re
from typing import Tuple

import dns.exception
import dns.resolver
from email_validator import EmailNotValidError, validate_email

logger = logging.getLogger(__name__)

# Common email domain typos -> suggested correct domain
_TYPO_DOMAINS: dict[str, str] = {
    "gamil.com": "gmail.com",
    "gmial.com": "gmail.com",
    "gmal.com": "gmail.com",
    "gnail.com": "gmail.com",
    "gmaill.com": "gmail.com",
    "gmaul.com": "gmail.com",
    "gmil.com": "gmail.com",
    "gimail.com": "gmail.com",
    "gmsil.com": "gmail.com",
    "gmail.co": "gmail.com",
    "gmail.con": "gmail.com",
    "gmail.cm": "gmail.com",
    "gmail.om": "gmail.com",
    "gmail.cpm": "gmail.com",
    "gmail.vom": "gmail.com",
    "gmail.xom": "gmail.com",
    "gmai.com": "gmail.com",
    "gmail.com.com": "gmail.com",
    "yaho.com": "yahoo.com",
    "yahooo.com": "yahoo.com",
    "yhoo.com": "yahoo.com",
    "yaoo.com": "yahoo.com",
    "yahoo.con": "yahoo.com",
    "yahoo.co": "yahoo.com",
    "hotmial.com": "hotmail.com",
    "hotmal.com": "hotmail.com",
    "hotamil.com": "hotmail.com",
    "hotmail.con": "hotmail.com",
    "outlok.com": "outlook.com",
    "outllok.com": "outlook.com",
    "outloook.com": "outlook.com",
    "outlook.con": "outlook.com",
    "iclod.com": "icloud.com",
    "icoud.com": "icloud.com",
    "icloud.con": "icloud.com",
    "protonmial.com": "protonmail.com",
    "protonmal.com": "protonmail.com",
}

_DISPOSABLE_DOMAINS: set[str] = {
    "mailinator.com",
    "tempmail.com",
    "temp-mail.org",
    "guerrillamail.com",
    "guerrillamail.net",
    "10minutemail.com",
    "yopmail.com",
    "sharklasers.com",
    "trashmail.com",
    "fakeinbox.com",
    "throwawaymail.com",
    "getnada.com",
    "dispostable.com",
    "maildrop.cc",
}

_BASIC_EMAIL_RE = re.compile(r"^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$")


def _domain_accepts_mail(resolver: dns.resolver.Resolver, domain: str) -> bool:
    """
    RFC 5321 Section 5.1 deliverability check:
    Accept domain if it publishes MX records OR fallback A/AAAA records.
    Reject if NXDOMAIN or null-MX (".").
    """
    try:
        mx_answers = resolver.resolve(domain, "MX")
        valid_mx = [
            r for r in mx_answers if str(getattr(r, "exchange", "")).strip(".") != ""
        ]
        return len(valid_mx) > 0
    except dns.resolver.NoAnswer:
        # RFC 5321 implicit MX fallback to A / AAAA
        for rtype in ("A", "AAAA"):
            try:
                addr_answers = resolver.resolve(domain, rtype)
                if addr_answers:
                    return True
            except (dns.resolver.NoAnswer, dns.resolver.NXDOMAIN):
                continue
        return False


def _validate_email_sync(raw_email: str, check_mx: bool = True) -> Tuple[bool, str]:
    """
    Validate an email address synchronously.
    Returns (is_valid, normalized_email_or_error_message).
    """
    email = (raw_email or "").strip().lower()
    if not email or "@" not in email or not _BASIC_EMAIL_RE.match(email):
        return (
            False,
            "Email address is not valid. Please enter a valid email address (example: name@gmail.com).",
        )

    local_part, domain = email.rsplit("@", 1)

    if domain in _TYPO_DOMAINS:
        suggested = f"{local_part}@{_TYPO_DOMAINS[domain]}"
        return (
            False,
            f"Email address is not correct. Did you mean '{suggested}'?",
        )

    if domain in _DISPOSABLE_DOMAINS:
        return (
            False,
            "Disposable or temporary email addresses are not allowed. Please use a valid personal email address.",
        )

    try:
        info = validate_email(email, check_deliverability=False)
        normalized = info.normalized.lower()
    except EmailNotValidError:
        return False, "Email address is not valid. Please check the spelling and try again."

    if check_mx:
        resolvers: list[dns.resolver.Resolver] = []
        # Prefer system resolver first (works behind container/corporate firewalls)
        try:
            sys_res = dns.resolver.Resolver()
            sys_res.timeout = 2.0
            sys_res.lifetime = 3.5
            resolvers.append(sys_res)
        except Exception:  # noqa: BLE001
            pass

        pub = dns.resolver.Resolver(configure=False)
        pub.nameservers = ["1.1.1.1", "8.8.8.8"]
        pub.timeout = 2.0
        pub.lifetime = 3.5
        resolvers.append(pub)

        for resolver in resolvers:
            try:
                if _domain_accepts_mail(resolver, domain):
                    return True, normalized
                return (
                    False,
                    f"Email address is not valid. The domain '{domain}' cannot receive emails.",
                )
            except dns.resolver.NXDOMAIN:
                return (
                    False,
                    f"Email address is not valid. The domain '{domain}' does not exist.",
                )
            except (dns.exception.Timeout, dns.resolver.NoNameservers):
                continue
            except Exception as exc:  # noqa: BLE001
                logger.warning("DNS lookup warning for domain '%s': %s", domain, exc)
                continue

        # Fail-open on transient DNS outage so signups are not globally blocked
        logger.warning(
            "DNS resolvers unreachable for '%s'; proceeding with RFC syntax validation.",
            domain,
        )

    return True, normalized


async def validate_email_address(raw_email: str, check_mx: bool = True) -> Tuple[bool, str]:
    """Run email validation (including DNS check) off the asyncio event loop."""
    return await asyncio.to_thread(_validate_email_sync, raw_email, check_mx)
