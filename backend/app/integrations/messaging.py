"""SMS and email under CASL. Nothing goes out without a stored express consent for that exact
contact, channel and purpose, and a STOP ends both purposes at once."""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Literal, Protocol
from uuid import UUID

from app.db import Conn

Channel = Literal["sms", "email"]
Purpose = Literal["service", "marketing"]
WORDING_VERSION = "2026-12-30"

WORDING = {
    ("service", "en"): "I agree that {name} may contact me by {channel} about the estimate and consultation I asked for. "
                       "I can stop these messages at any time.",
    ("marketing", "en"): "I agree that {name} may also send me follow-ups and offers by {channel}. "
                         "I can stop these messages at any time.",
    ("service", "fr"): "J'accepte que {name} communique avec moi par {channel} au sujet de l'estimation et de la "
                       "consultation que j'ai demandées. Je peux arrêter ces messages en tout temps.",
    ("marketing", "fr"): "J'accepte aussi que {name} m'envoie des suivis et des offres par {channel}. "
                         "Je peux arrêter ces messages en tout temps.",
}
CHANNEL_NAMES = {("sms", "en"): "text message", ("email", "en"): "email",
                 ("sms", "fr"): "message texte", ("email", "fr"): "courriel"}


@dataclass(frozen=True)
class Template:
    purpose: Purpose
    needs_booking: bool
    subject: dict[str, str]
    body: dict[str, str]


TEMPLATES = {
    "booking_confirmation": Template(
        "service", True,
        {"en": "Your site assessment is booked", "fr": "Votre visite est confirmée"},
        {"en": "Hi {first}, your site assessment with {name} is booked for {when}.",
         "fr": "Bonjour {first}, votre visite avec {name} est confirmée pour {when}."}),
    "estimate_ready": Template(
        "service", False,
        {"en": "Your ballpark estimate", "fr": "Votre estimation approximative"},
        {"en": "Hi {first}, your ballpark estimate from {name} is ready in the page where you asked for it. "
               "It is not a quote.",
         "fr": "Bonjour {first}, votre estimation approximative de {name} est prête sur la page où vous l'avez "
               "demandée. Ce n'est pas une soumission."}),
    "quote_follow_up": Template(
        "marketing", False,
        {"en": "Any questions about your solar estimate?", "fr": "Des questions sur votre estimation solaire?"},
        {"en": "Hi {first}, do you have any questions about your solar estimate? {name} is happy to help.",
         "fr": "Bonjour {first}, avez-vous des questions sur votre estimation solaire? {name} peut vous aider."}),
}
FOOTER = {"en": "{name}, {address}. {contact}. Reply STOP to end these messages.",
          "fr": "{name}, {address}. {contact}. Répondez ARRET pour ne plus recevoir ces messages."}


class NotAllowed(Exception):
    pass


class Sender(Protocol):
    def send(self, channel: Channel, recipient: str, subject: str | None, body: str) -> None: ...


def normalise_phone(raw: str) -> str:
    digits = re.sub(r"\D", "", raw)
    if len(digits) == 11 and digits[0] == "1":
        digits = digits[1:]
    if not re.fullmatch(r"[2-9]\d{2}[2-9]\d{6}", digits):
        raise ValueError("not a Canadian or US phone number")
    return "+1" + digits


def wording(tenant_name: str, channel: Channel, purpose: Purpose, language: str) -> tuple[str, str]:
    text = WORDING[purpose, language].format(name=tenant_name, channel=CHANNEL_NAMES[channel, language])
    return f"{purpose}.{channel}.{language}.{WORDING_VERSION}", text


def contact_of(lead: dict[str, Any], channel: Channel) -> str:
    contact = lead["phone"] if channel == "sms" else lead["email"]
    if not contact:
        raise NotAllowed(f"no contact for {channel}")
    return contact


def record_consent(conn: Conn, tenant: dict[str, Any], lead: dict[str, Any], channel: Channel, purpose: Purpose,
                   wording_id: str, ip: str | None, user_agent: str | None) -> int:
    expected, text = wording(tenant["name"], channel, purpose, lead["language"])
    if wording_id != expected:
        raise NotAllowed("the consent wording shown is out of date")
    row = conn.execute(
        "INSERT INTO consent_events (tenant_id, lead_id, channel, contact, purpose, action, wording_id, wording, method, "
        "ip, user_agent) VALUES (%s, %s, %s, %s, %s, 'granted', %s, %s, 'widget_checkbox', %s, %s) RETURNING id",
        (tenant["id"], lead["id"], channel, contact_of(lead, channel), purpose, wording_id, text, ip,
         (user_agent or "")[:400])).fetchone()
    assert row
    return row["id"]


def withdraw(conn: Conn, tenant_id: UUID, channel: Channel, contact: str, method: str) -> None:
    for purpose in ("service", "marketing"):
        conn.execute(
            "INSERT INTO consent_events (tenant_id, channel, contact, purpose, action, method) "
            "VALUES (%s, %s, %s, %s, 'withdrawn', %s)", (tenant_id, channel, contact, purpose, method))


def active_consent(conn: Conn, tenant_id: UUID, channel: Channel, contact: str, purpose: Purpose) -> int | None:
    row = conn.execute(
        "SELECT id, action FROM consent_events WHERE tenant_id = %s AND channel = %s AND contact = %s AND purpose = %s "
        "ORDER BY id DESC LIMIT 1", (tenant_id, channel, contact, purpose)).fetchone()
    return row["id"] if row and row["action"] == "granted" else None


def send_template(conn: Conn, tenant: dict[str, Any], lead: dict[str, Any], channel: Channel, name: str,
                  sender: Sender | None, when: str | None = None) -> str:
    """Returns the message status. With no provider set up the message is stored, not sent."""
    template = TEMPLATES.get(name)
    if template is None:
        raise NotAllowed("unknown template")
    contact = contact_of(lead, channel)
    consent_id = active_consent(conn, tenant["id"], channel, contact, template.purpose)
    if consent_id is None:
        raise NotAllowed(f"no express consent for {template.purpose} messages by {channel}")
    if not tenant["mailing_address"]:
        raise NotAllowed("the installer has no mailing address on file, which CASL requires")
    if template.needs_booking and not when:
        raise NotAllowed("no confirmed booking")
    lang = lead["language"]
    fields = {"first": lead["name"].split()[0], "name": tenant["name"], "when": when or "",
              "address": tenant["mailing_address"], "contact": tenant["contact_line"]}
    body = template.body[lang].format(**fields) + "\n" + FOOTER[lang].format(**fields)
    subject = template.subject[lang] if channel == "email" else None
    status = "held_no_provider"
    if sender:
        try:
            sender.send(channel, contact, subject, body)
            status = "sent"
        except Exception:
            status = "failed"
    conn.execute(
        "INSERT INTO messages (tenant_id, lead_id, channel, template, purpose, recipient, subject, body, consent_id, "
        "status) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
        (tenant["id"], lead["id"], channel, name, template.purpose, contact, subject, body, consent_id, status))
    return status
