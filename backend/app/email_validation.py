from __future__ import annotations

import asyncio
import logging
import re
from typing import Tuple

import dns.resolver
from email_validator import EmailNotValidError, validate_email

logger = logging.getLogger(__name__)

# Common email domain typos -> suggested correct domain
_TYPO_DOMAINS: dict[str, str] = {
    # Gmail typos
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
    # Yahoo typos
    "yaho.com": "yahoo.com",
    "yahooo.com": "yahoo.com",
    "yhoo.com": "yahoo.com",
    "yaoo.com": "yahoo.com",
    "yahoo.con": "yahoo.com",
    "yahoo.co": "yahoo.com",
    # Outlook / Hotmail typos
    "hotmial.com": "hotmail.com",
    "hotmal.com": "hotmail.com",
    "hotamil.com": "hotmail.com",
    "hotmail.con": "hotmail.com",
    "outlok.com": "outlook.com",
    "outllok.com": "outlook.com",
    "outloook.com": "outlook.com",
    "outlook.con": "outlook.com",
    # iCloud / Proton typos
    "iclod.com": "icloud.com",
    "icoud.com": "icloud.com",
    "icloud.con": "icloud.com",
    "protonmial.com": "protonmail.com",
    "protonmal.com": "protonmail.com",
}

# Common disposable / throwaway email domains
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


def _validate_email_sync(raw_email: str, check_mx: bool = True) -> Tuple[bool, str]:
    """
    Validate an email address synchronously.
    Returns (is_valid, normalized_email_or_error_message).
    """
    email = (raw_email or "").strip().lower()
    if not email or "@" not in email or not _BASIC_EMAIL_RE.match(email):
        return False, "Email address is not valid. Please enter a valid email address (example: name@gmail.com)."

    local_part, domain = email.rsplit("@", 1)

    # 1. Catch common domain spelling mistakes before DNS lookup (some typo domains like gamil.com have parked MX records)
    if domain in _TYPO_DOMAINS:
        suggested = f"{local_part}@{_TYPO_DOMAINS[domain]}"
        return (
            False,
            f"Email address is not correct. Did you mean '{suggested}'?",
        )

    # 2. Block disposable / temporary email services
    if domain in _DISPOSABLE_DOMAINS:
        return (
            False,
            "Disposable or temporary email addresses are not allowed. Please use a valid personal email address.",
        )

    # 3. Strict RFC syntax validation via email-validator
    try:
        info = validate_email(email, check_deliverability=False)
        normalized = info.normalized.lower()
    except EmailNotValidError:
        return False, "Email address is not valid. Please check the spelling and try again."

    # 4. Real DNS MX record deliverability check (ensures domain actually exists and accepts mail)
    if check_mx:
        resolvers = []
        pub = dns.resolver.Resolver(configure=False)
        pub.nameservers = ["8.8.8.8", "1.1.1.1"]
        pub.timeout = 2.5
        pub.lifetime = 4.0
        resolvers.append(pub)
        try:
            sys_res = dns.resolver.Resolver()
            sys_res.timeout = 2.5
            sys_res.lifetime = 4.0
            resolvers.append(sys_res)
        except Exception:  # noqa: BLE001
            pass

        last_timeout = False
        for resolver in resolvers:
            try:
                mx_records = resolver.resolve(domain, "MX")
                if mx_records:
                    return True, normalized
                return (
                    False,
                    f"Email address is not valid. The domain '{domain}' cannot receive emails.",
                )
            except (dns.resolver.NXDOMAIN, dns.resolver.NoAnswer, dns.resolver.NoNameservers):
                return (
                    False,
                    f"Email address is not valid. The domain '{domain}' does not exist or cannot receive emails.",
                )
            except dns.exception.Timeout:
                last_timeout = True
                continue
            except Exception as exc:  # noqa: BLE001
                logger.warning("Unexpected DNS error for domain '%s': %s", domain, exc)
                continue

        if last_timeout:
            logger.warning("All DNS MX lookups timed out for domain '%s'.", domain)
            return (
                False,
                f"Email address could not be verified. Please make sure '{domain}' is a valid email domain.",
            )

    return True, normalized


async def validate_email_address(raw_email: str, check_mx: bool = True) -> Tuple[bool, str]:
    """Run email validation (including DNS MX check) off the asyncio event loop."""
    return await asyncio.to_thread(_validate_email_sync, raw_email, check_mx)
