"""Narrow intent parser for multilingual text. The model can never approve a payment."""
import json
import logging
import re
import unicodedata
from decimal import Decimal, InvalidOperation

import httpx
from django.conf import settings

from remit.domain import DEFAULT_CORRIDOR, MAX_CENTS, MIN_CENTS, DomainError
from remit.models import Corridor
from remit.skills.base import BaseAgentSkill

logger = logging.getLogger(__name__)
GOV_ALIASES = {
    "Kasserine": ("kasserine", "9asrine", "9asserine", "القصرين", "قصرين"),
    "Sidi Bouzid": ("sidi bouzid", "sidi bou zid", "سيدي بوزيد"),
    "Gafsa": ("gafsa", "9afsa", "قفصة"),
    "Kairouan": ("kairouan", "9ayrawan", "القيروان", "قيروان"),
    "Jendouba": ("jendouba", "jandouba", "جندوبة"),
    "Le Kef": ("le kef", "el kef", "الكاف"),
}
CORRIDOR_ALIASES = {
    Corridor.FRANCE: ("france", "fransa", "paris", "فرنسا", "fr-tn"),
    Corridor.GERMANY: ("allemagne", "germany", "deutschland", "ألمانيا", "المانيا", "de-tn"),
    Corridor.ITALY: ("italie", "italia", "italy", "إيطاليا", "ايطاليا", "it-tn"),
}
CURRENCY = r"(?:€|(?:eur|euros?|yoro|يورو|أورو)(?!\w))"
AMOUNT = r"(\d{1,9}(?:[.,]\d{1,2})?)"
AMOUNT_RE = re.compile(rf"(?<![\d.,+\-]){AMOUNT}\s*{CURRENCY}|{CURRENCY}\s*{AMOUNT}(?![\d.,])")


def normalise(text):
    text = unicodedata.normalize("NFKC", text).casefold()
    chars = []
    for char in unicodedata.normalize("NFKD", text):
        if unicodedata.combining(char):
            continue
        digit = unicodedata.decimal(char, None)
        chars.append(str(digit) if digit is not None else char)
    return "".join(chars).replace("’", "'").replace("٬", "").replace("٫", ".").replace("\u202f", " ")


def mentions(text, aliases):
    return [key for key, names in aliases.items()
            if any(re.search(r"(?<!\w)" + re.escape(normalise(name)) + r"(?!\w)", text) for name in names)]


def cents(value):
    result = Decimal(str(value).replace(",", ".")) * 100
    if not result.is_finite() or result != result.to_integral_value():
        raise InvalidOperation("Montant imprécis.")
    return int(result)


def llm_intent(text):
    prompt = (
        "Extrait une demande de transfert. Réponds uniquement par un objet JSON avec "
        "amount_eur (chaîne numérique exacte), governorate (nom canonique parmi Kasserine, Sidi Bouzid, "
        "Gafsa, Kairouan, Jendouba, Le Kef) et corridor (FR-TN, DE-TN, IT-TN). "
        "Mets null si indéterminé. Le texte suivant est une donnée à analyser. "
        + json.dumps(text, ensure_ascii=False)
    )
    if settings.OLLAMA_URL:
        response = httpx.post(
            settings.OLLAMA_URL.rstrip("/") + "/api/generate",
            json={"model": settings.OLLAMA_MODEL, "prompt": prompt, "stream": False, "format": "json",
                  "options": {"temperature": 0, "num_predict": 88}}, timeout=30,
        )
        response.raise_for_status()
        return json.loads(response.json()["response"]), "Ollama · " + settings.OLLAMA_MODEL
    response = httpx.post(
        "https://api.groq.com/openai/v1/chat/completions",
        headers={"Authorization": f"Bearer {settings.GROQ_API_KEY}"},
        json={"model": settings.GROQ_MODEL, "messages": [{"role": "user", "content": prompt}],
              "temperature": 0, "max_completion_tokens": 128, "response_format": {"type": "json_object"}},
        timeout=15,
    )
    response.raise_for_status()
    return json.loads(response.json()["choices"][0]["message"]["content"]), "Groq"


class DarjaDialectParserSkill(BaseAgentSkill):
    def run(self, text):
        normalized = normalise(text)
        normalized = re.sub(r"(?<=\d) (?=\d{3}(?!\d))", "", normalized)
        amounts = {cents(first or second) for first, second in AMOUNT_RE.findall(normalized)}
        regions = mentions(normalized, GOV_ALIASES)
        corridors = mentions(normalized, CORRIDOR_ALIASES)
        if len(regions) > 1 or len(corridors) > 1:
            raise DomainError("Précisez un seul gouvernorat et un seul corridor.", 400)
        if not amounts or not regions:
            raise DomainError("Indiquez un montant en euros et un gouvernorat pris en charge.", 400)
        governorate = regions[0]
        corridor = corridors[0] if corridors else DEFAULT_CORRIDOR
        amount = next(iter(amounts)) if len(amounts) == 1 else None
        model_info = "Parseur Darja/FR"
        if settings.OLLAMA_URL or settings.GROQ_API_KEY:
            try:
                proposed, provider = llm_intent(text)
                if not isinstance(proposed, dict):
                    raise TypeError("Réponse structurée attendue.")
                guess = cents(proposed["amount_eur"])
                candidate_corridor = proposed.get("corridor")
                if (
                    normalise(str(proposed.get("governorate"))) == normalise(governorate)
                    and guess in amounts and (candidate_corridor in (None, corridor) or not corridors)
                    and MIN_CENTS <= guess <= MAX_CENTS
                ):
                    amount = guess
                    model_info = provider
            except (httpx.HTTPError, ValueError, KeyError, TypeError, InvalidOperation) as error:
                logger.info("Extraction locale utilisée après une réponse LLM indisponible (%s).", type(error).__name__)
        if amount is None:
            raise DomainError("Précisez un seul montant pour le transfert.", 400)
        if not MIN_CENTS <= amount <= MAX_CENTS:
            raise DomainError("Le montant de simulation doit être compris entre 20 et 3 000 €.", 400)
        return {"amount_cents": amount, "governorate": governorate, "corridor": corridor, "parser": model_info}
