"""Explicitly restored residence equipment; no catalogue or database dependency.

Native premium classification stays intact. A reward release is not permission
to sell the model at NPC shops or put it into ordinary random loot.
"""

# Owner-approved reward of Anabel's debt/ring chain. No other P model is opened.
RESTORED = {25423: "Узи (P): награда цепочки Анабель «Разобраться с долгами»"}
REQUIRED_STATUS = 1  # Both registration (10 G) and permit (30 G) qualify.
STATUS_REQUIRED = "Для использования этого предмета нужна действующая прописка или ВНЖ"
MODEL_UNAVAILABLE = "Этот предмет (P) пока недоступен для использования"


def restored(type_id):
    return type_id in RESTORED


def status_error(type_id, character):
    """Only a server Character decides entitlement; no per-action DB reads."""
    if not restored(type_id):
        return MODEL_UNAVAILABLE
    if character is None or character.premium_level() < REQUIRED_STATUS:
        return STATUS_REQUIRED
    return None
