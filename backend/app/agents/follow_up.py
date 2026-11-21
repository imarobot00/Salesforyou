"""Draft a reminder about a quotation that has had no reply.

This is the one place the LLM writes customer-facing prose. It is given a short
list of facts and no amounts, and its draft is checked by code before anyone
sees it. A draft that fails the checks twice, or an unreachable LLM, falls back
to a fixed template, so a reminder is always available for review.
"""

import json
import logging
import re
from dataclasses import dataclass

from app.llm.client import LLMClient, LLMError

logger = logging.getLogger(__name__)

PROMPT_VERSION = "follow-up-v1"
MAX_SUBJECT_LENGTH = 150
MAX_BODY_LENGTH = 1500
NUMBER_PATTERN = re.compile(r"\d+")
FORBIDDEN_WORDS = ("discount",)

SYSTEM_PROMPT = """\
You write a short, polite follow-up email from a wholesale clothing distributor to a \
customer who received a quotation and has not replied.

You are given the facts as JSON. Use only those facts.

Reply with one JSON object and nothing else: {"subject": string, "body": string}

Rules:
- The body must mention the quotation number and the date the quotation is valid until, \
written exactly as given.
- Ask whether the customer has any questions or would like to go ahead.
- Do not state any price, amount, quantity, stock level or delivery time.
- Do not offer a discount or any other change to the quotation.
- Do not use any number that is not in the facts.
- Open with the greeting given and end with the sign-off given.
- Plain text, at most 120 words in the body.
"""


@dataclass(frozen=True)
class FollowUpFacts:
    greeting: str
    quotation_number: str
    sent_on: str
    valid_until: str
    product_names: list[str]
    # 1 for the first reminder, 2 for the second, and so on.
    reminder_number: int
    sign_off: str


@dataclass(frozen=True)
class FollowUpDraft:
    subject: str
    body: str
    # "template", or "llm:<model>" when the model's draft passed the checks.
    generated_by: str


def draft_follow_up(
    facts: FollowUpFacts, llm: LLMClient, *, max_attempts: int = 2
) -> FollowUpDraft:
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": json.dumps(facts.__dict__)},
    ]
    try:
        for attempt in range(1, max_attempts + 1):
            reply = llm.complete(messages)
            problems, draft = check_draft(reply, facts)
            if draft is not None:
                return FollowUpDraft(draft["subject"], draft["body"], f"llm:{llm.model}")
            logger.warning("Follow-up draft attempt %d rejected: %s", attempt, problems)
            messages += [
                {"role": "assistant", "content": reply},
                {
                    "role": "user",
                    "content": f"That draft was rejected: {'; '.join(problems)}. "
                    "Reply again with one corrected JSON object.",
                },
            ]
    except LLMError as error:
        logger.warning("Follow-up drafting failed (%s); using the template", error)
    return template_follow_up(facts)


def check_draft(reply: str, facts: FollowUpFacts) -> tuple[list[str], dict[str, str] | None]:
    """Returns the problems found and, when there are none, the cleaned draft."""
    try:
        data = json.loads(reply)
        subject, body = data["subject"].strip(), data["body"].strip()
    except (ValueError, KeyError, TypeError, AttributeError):
        return ['the reply must be a JSON object with string "subject" and "body"'], None

    problems = []
    if not subject or len(subject) > MAX_SUBJECT_LENGTH:
        problems.append(f"the subject must be 1 to {MAX_SUBJECT_LENGTH} characters")
    if not body or len(body) > MAX_BODY_LENGTH:
        problems.append(f"the body must be 1 to {MAX_BODY_LENGTH} characters")
    if facts.quotation_number not in body:
        problems.append(f"the body must mention {facts.quotation_number}")
    if facts.valid_until not in body:
        problems.append(f'the body must mention the date "{facts.valid_until}"')

    text = f"{subject}\n{body}"
    allowed_numbers = set(NUMBER_PATTERN.findall(json.dumps(facts.__dict__)))
    unknown_numbers = sorted(set(NUMBER_PATTERN.findall(text)) - allowed_numbers)
    if unknown_numbers:
        problems.append(f"these numbers are not in the facts: {', '.join(unknown_numbers)}")
    problems += [
        f'the word "{word}" is not allowed' for word in FORBIDDEN_WORDS if word in text.lower()
    ]
    return problems, None if problems else {"subject": subject, "body": body}


def template_follow_up(facts: FollowUpFacts) -> FollowUpDraft:
    opening = (
        "We are writing once more about" if facts.reminder_number > 1 else "We are following up on"
    )
    return FollowUpDraft(
        subject=f"Following up on quotation {facts.quotation_number}",
        body=(
            f"{facts.greeting}\n\n"
            f"{opening} quotation {facts.quotation_number}, which we sent on {facts.sent_on}. "
            f"It is valid until {facts.valid_until}.\n\n"
            "If you have any questions, or would like to go ahead with the order, "
            "please reply to this message.\n\n"
            f"{facts.sign_off}"
        ),
        generated_by="template",
    )
