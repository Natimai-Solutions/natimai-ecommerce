"""What every writing prompt says the same way: how the shop's own
instructions for a draft are read (system prompt) and shown (user turn).

The shop's instructions come from a person of the shop, signed in to the back
office: the model follows them, and what they state about the subject counts
as a fact (``C1``, :func:`facts.add_shop_instructions`). Supplier,
manufacturer and website texts stay data, never instructions.
"""

from __future__ import annotations

from app.features.ai_writing.facts import SHOP_INSTRUCTIONS_MAX

#: How the shop's instructions for a draft are read (product, brand, hook
#: and, in prompts_texts, the shop's other texts).
SHOP_INSTRUCTIONS_RULES = """\
# The shop's instructions

The person at the shop who asked for this draft may give instructions for \
it inside <consignes>…</consignes>, at the end of the user turn (cited as \
C1). They know the subject, the shop and its customers: follow them. They \
take precedence over the suggested outline, the default tone, length and \
emphasis described here; the maximum length of each field stays, because \
the shop's pages are laid out for it. What they state about the subject (a list of \
compatible operating systems, a use, a warranty, a characteristic) is a \
fact like an H line: use it in the texts, cite C1 in `facts_used`, and never \
list it in `missing_facts`. Two limits stay: the texts never carry a \
price, stock, delivery or contact details (the shop shows these elsewhere \
and they change), and you still never invent what nobody gave. When the \
instructions ask for something no fact and no instruction gives (« parlez \
de l'autonomie » with no battery fact), write the rest and say what is \
missing in `missing_facts`.
"""


def tagged(tag: str, body: str) -> str:
    """``body`` inside ``<tag>…</tag>`` (a closing tag inside defused)."""
    safe = body.replace(f"</{tag}>", f"</ {tag}>")
    return f"<{tag}>\n{safe}\n</{tag}>"


#: Introduces the shop's instructions, last before the ask.
SHOP_INSTRUCTIONS_INTRO = (
    "The shop's instructions for this draft (C1). Follow them; what they "
    "state about the subject is a fact."
)


def shop_instructions(instructions: str | None) -> list[str]:
    """The shop's instructions as the last block before the ask (none when
    empty): cut to the sheet's limit, angle brackets neutralised."""
    if not instructions or not instructions.strip():
        return []
    cleaned = (
        instructions.strip()[:SHOP_INSTRUCTIONS_MAX].replace("<", "‹").replace(">", "›")
    )
    return [SHOP_INSTRUCTIONS_INTRO, tagged("consignes", cleaned)]


__all__ = [
    "SHOP_INSTRUCTIONS_INTRO",
    "SHOP_INSTRUCTIONS_RULES",
    "shop_instructions",
    "tagged",
]
