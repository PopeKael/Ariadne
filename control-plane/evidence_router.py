"""Deterministic evidence-first routing for Home responses.

The language model may interpret a request, but it does not get to decide that
cheaply verifiable factual claims can be answered from memory.  This module is
deliberately small and provider-independent: it returns policy facts only;
execution remains in the existing Home/Vault path and the search registry.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any


VERIFY_WORDS = frozenset({"check", "verify", "research", "look", "lookup", "find"})
CURRENT_WORDS = frozenset({
    "current", "currently", "today", "still", "latest", "recent", "recently",
    "status", "price", "prices", "version", "versions", "release", "released", "update",
    "updated", "available", "exists", "working", "works", "open", "closed",
})
PRECISION_WORDS = frozenset({"exact", "exactly", "date", "dates", "quote", "quoted", "quotation", "statistic", "statistics", "percentage", "number"})
CONFLICT_WORDS = frozenset({"conflicting", "contradictory", "contradiction", "disagree", "but", "versus", "vs"})
FACTUAL_STARTERS = frozenset({"who", "what", "where", "when", "which", "is", "are", "was", "were", "did", "does", "do", "how"})
KNOWN_PERSONAL_TERMS = frozenset({
    "warren", "wazza", "chanya", "ariadne", "pope", "kael", "partner", "girlfriend", "boyfriend",
    "wife", "husband", "family", "cousin", "mother", "mum", "father", "dad",
})
PERSONAL_HISTORY_WORDS = frozenset({"prior", "before", "remember", "decided", "discussed", "history", "vault", "source", "citation", "cite"})
PERSONAL_FACT_WORDS = frozenset({
    "actually", "really", "ever", "seen", "read", "watched", "heard", "said", "told", "met", "used",
    "decided", "agreed", "confirmed", "confirm", "verified", "verify",
})
GENERIC_NAMED_WORDS = frozenset({
    "what", "where", "when", "which", "who", "is", "are", "was", "were", "did", "does", "do",
    "how", "the", "this", "that", "still", "there", "and", "or", "it", "work", "works",
})
STORY_CONTEXT_WORDS = frozenset({"article", "story", "document", "paper", "passage", "source"})
CONTEXT_REFERENCE_WORDS = frozenset({"this", "that", "the", "it", "above", "attached"})


@dataclass(frozen=True)
class EvidenceDecision:
    """The controller's evidence requirements for one Home request."""

    use_vault: bool
    external_search: bool
    verification_required: bool
    current_information: bool
    explicit_verification: bool
    named_or_obscure: bool
    personal_context: bool
    personal_fact_verification: bool
    quiet_personal_context: bool
    reason_codes: tuple[str, ...]
    failure_message: str = "I couldn't verify that from the Vault or live sources, so I don't want to guess."

    def as_dict(self) -> dict[str, Any]:
        return {
            "use_vault": self.use_vault,
            "external_search": self.external_search,
            "verification_required": self.verification_required,
            "current_information": self.current_information,
            "explicit_verification": self.explicit_verification,
            "named_or_obscure": self.named_or_obscure,
            "personal_context": self.personal_context,
            "personal_fact_verification": self.personal_fact_verification,
            "quiet_personal_context": self.quiet_personal_context,
            "reason_codes": list(self.reason_codes),
            "failure_message": self.failure_message,
        }


def _words(value: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", str(value or "").casefold())


def _capitalized_name_phrase(query: str) -> bool:
    # This intentionally errs toward verification for named places/products.
    # A title-cased two-word phrase is cheap to verify and expensive to invent.
    return bool(re.search(r"\b[A-Z][A-Za-z0-9'’-]+(?:\s+[A-Z][A-Za-z0-9'’-]+){1,}\b", query))


def _personal_context_present(query: str, semantic: dict[str, Any]) -> bool:
    words = set(_words(query))
    if bool(semantic.get("needs_personal_history")):
        return True
    return bool(words.intersection(KNOWN_PERSONAL_TERMS)) or (
        bool(words.intersection({"i", "me", "my", "mine", "our", "ours", "us", "we"}))
        and bool(words.intersection({"people", "relationship", "context", "life", "work", "channel", "project", "history", "preference", "preferences"}))
    )


def _personal_fact_verification(query: str, personal_context: bool, explicit_verification: bool) -> bool:
    if not personal_context:
        return False
    folded = query.casefold()
    words = set(_words(query))
    if explicit_verification:
        # Current research enriched by project context is not verification of
        # a personal act, decision, or history.
        if words.intersection(CURRENT_WORDS) and words.intersection({"project", "setup", "channel", "workflow"}) and not words.intersection(PERSONAL_FACT_WORDS | PERSONAL_HISTORY_WORDS):
            return False
        return True
    if not words.intersection(PERSONAL_FACT_WORDS):
        return False
    asks_about_history = (
        folded.rstrip().endswith("?")
        or bool(re.match(r"\s*(?:what|when|where|whether|if)\b", folded))
        or bool(re.search(
            r"\b(?:tell me|let me know|do you know|can you tell me)\b.{0,100}\b(?:what|when|whether|if)\b",
            folded,
        ))
    )
    return asks_about_history


def _remove_known_personal_terms(query: str) -> str:
    pattern = r"\b(?:" + "|".join(re.escape(item) for item in sorted(KNOWN_PERSONAL_TERMS, key=len, reverse=True)) + r")\b"
    return re.sub(pattern, "", query, flags=re.IGNORECASE)


def _remove_assistant_invocation(query: str) -> str:
    """Keep a direct address to Ariadne from being treated as a named subject."""
    return re.sub(
        r"^\s*(?:(?:hey|okay|hi|hello)[,!]?\s+)?ariadne\s*[,!:]\s*",
        "",
        query,
        flags=re.IGNORECASE,
    )


def classify_request(query: str, planner_result: dict[str, Any] | None = None) -> dict[str, Any]:
    words = _words(query)
    word_set = set(words)
    planner = planner_result if isinstance(planner_result, dict) else {}
    semantic = planner.get("semantic") if isinstance(planner.get("semantic"), dict) else {}
    plan = planner.get("plan") if isinstance(planner.get("plan"), dict) else {}
    policy = planner.get("policy") if isinstance(planner.get("policy"), dict) else {}
    policy_overrides = policy.get("policy_overrides") if isinstance(policy.get("policy_overrides"), list) else []
    self_contained_attachment_discussion = "self_contained_attachment_discussion" in policy_overrides
    reasons: list[str] = []

    explicit = bool(re.search(r"\b(?:search|browse)\b.*\b(?:web|internet|online)\b|\bweb\s+(?:search|research)\b", query.casefold())) or bool(word_set.intersection(VERIFY_WORDS)) or bool(re.search(r"\blook\s+up\b|\bfind\s+out\b", query.casefold()))
    conversational_greeting = bool(re.search(r"\bhow\s+(are|is)\s+you\b|\bhow'?s\s+it\s+going\b", query.casefold()))
    current = (
        bool(word_set.intersection(CURRENT_WORDS))
        or bool(re.search(r"\b20\d{2}\b|\bthis\s+(month|week|year)\b|\bright\s+now\b", query.casefold()))
    ) and not conversational_greeting and (
        query.strip().endswith("?") or explicit
        or bool(re.match(r"\s*(?:what|which|where|when|who|how|is|are|does|do|can|tell|show|give|summarize|summarise)\b", query, re.I))
    )
    asks_when = "when" in word_set and (
        query.strip().endswith("?")
        or bool(re.match(r"\s*(?:when|what\s+date)\b", query, re.IGNORECASE))
        or bool(re.search(r"\b(?:tell|show|find|check|verify|research|look\s+up|know)\b.{0,80}\bwhen\b", query, re.IGNORECASE))
    )
    precise = bool(word_set.intersection(PRECISION_WORDS)) or asks_when
    conflict = bool(word_set.intersection(CONFLICT_WORDS))
    subject_query = _remove_assistant_invocation(query)
    personal_context = _personal_context_present(subject_query, semantic) or (
        "vault" in word_set and explicit
    )
    self_contained_clarification = "self_contained_clarification" in policy_overrides
    if self_contained_clarification:
        # Follow the controller's explicit decision to answer from the current
        # message. Raw planner history flags must not silently re-enable Vault
        # retrieval in the evidence router.
        personal_context = False
    planner_requests_research = bool(
        plan.get("primary_source") == "external"
        or "external-research" in (plan.get("tools") if isinstance(plan.get("tools"), list) else [])
    )
    # A name used to address Ariadne is not evidence that the user wants a
    # personal-history lookup. Respect the planner's public-research reading.
    if planner_requests_research and not bool(semantic.get("needs_personal_history")):
        personal_context = False
    personal_fact_verification = _personal_fact_verification(query, personal_context, explicit)
    named_query = subject_query
    named = (
        _capitalized_name_phrase(_remove_known_personal_terms(named_query))
        if personal_context else _capitalized_name_phrase(named_query)
    )
    if not named:
        meaningful = [word for word in words if len(word) >= 4 and word not in GENERIC_NAMED_WORDS]
        named = len(meaningful) >= 2 and bool(word_set.intersection({"place", "town", "city", "person", "product", "company", "organisation", "organization", "clock", "museum", "station", "building"}))
    planner_current = bool(semantic.get("needs_current_information")) and not self_contained_attachment_discussion
    planner_low_confidence = isinstance(semantic.get("confidence"), (int, float)) and float(semantic["confidence"]) < 0.55
    planner_ambiguous = str(semantic.get("ambiguity") or "").casefold() == "high"
    factual = bool(words and words[0] in FACTUAL_STARTERS) and not conversational_greeting
    if not (factual or explicit or planner_requests_research or planner_current or query.strip().endswith("?")):
        named = False

    for enabled, code in (
        (current or planner_current, "current_information"),
        (explicit, "explicit_verification"),
        (planner_requests_research, "planner_external_research"),
        (named, "named_or_obscure"),
        (precise, "precision_claim"),
        (conflict or planner_ambiguous, "conflicting_or_ambiguous"),
        (planner_low_confidence, "low_interpretation_confidence"),
        (personal_fact_verification, "personal_fact_verification"),
    ):
        if enabled:
            reasons.append(code)

    # Planner ambiguity is a safety signal, not evidence authorization.  An
    # underspecified conversational request must not turn into an arbitrary
    # Vault search; the caller either supplies the missing attachment/context
    # or receives a clear request for it.
    verification_required = bool(reasons) and (
        factual or explicit or planner_requests_research or named or current or planner_current or precise
        or conflict or planner_low_confidence or personal_fact_verification
    )
    return {
        "current_information": current or planner_current,
        "explicit_verification": explicit,
        "named_or_obscure": named,
        "personal_context": personal_context,
        "personal_fact_verification": personal_fact_verification,
        "precision_claim": precise,
        "conflicting_or_ambiguous": conflict or planner_ambiguous,
        "low_interpretation_confidence": planner_low_confidence,
        "factual": factual,
        "verification_required": verification_required,
        "reason_codes": reasons,
    }


def decide(
    query: str,
    *,
    planner_result: dict[str, Any] | None,
    vault_mode: str,
    vault_available: bool,
    search_available: bool,
    attachments_present: bool = False,
) -> EvidenceDecision:
    classification = classify_request(query, planner_result)
    semantic = planner_result.get("semantic") if isinstance(planner_result, dict) and isinstance(planner_result.get("semantic"), dict) else {}
    policy = planner_result.get("policy", {}) if isinstance(planner_result, dict) else {}
    # A grounded update is supplied evidence, not a request to verify whether
    # the user's correction is true. Preserve explicit verification/research.
    if (policy.get("conversation_update_sufficient") and not classification["explicit_verification"]
            and not semantic.get("needs_current_information")):
        classification["verification_required"] = False
        classification["personal_fact_verification"] = False
        classification["current_information"] = False
        classification["reason_codes"] = ["current_conversation_update_sufficient"]
    query_words = set(_words(query))
    references_missing_context = (
        not attachments_present
        and bool(query_words.intersection(STORY_CONTEXT_WORDS))
        and bool(query_words.intersection(CONTEXT_REFERENCE_WORDS))
    )
    explicit_vault_document = bool(re.search(
        r"\b(?:document|file|note|source)\s+(?:titled|named|called)\s+['\"“][^'\"”]+['\"”]",
        query,
        re.IGNORECASE,
    )) and ("vault" in query_words or plan.get("primary_source") == "vault" or bool(plan.get("use_vault")))
    if explicit_vault_document:
        references_missing_context = False
    planner_intent = str(semantic.get("intent") or "").casefold()
    references_missing_context = references_missing_context or (
        not attachments_present
        and planner_intent == "analyze_story"
        and str(semantic.get("ambiguity") or "").casefold() == "high"
    )
    if references_missing_context:
        return EvidenceDecision(
            use_vault=False,
            external_search=False,
            verification_required=True,
            current_information=False,
            explicit_verification=False,
            named_or_obscure=False,
            personal_context=False,
            personal_fact_verification=False,
            quiet_personal_context=False,
            reason_codes=("missing_attachment_context",),
            failure_message="I don't have the referenced story attached to this Home chat. Please select the article again and retry.",
        )
    # Conversation and history intent come from the semantic interpretation
    # above. Isolated words such as "decided" in a request to audit a research
    # response must not independently force retrieval from personal memory.
    personal = bool(classification["personal_context"])
    mode = vault_mode if vault_mode in {"all", "auto", "local", "always", "never"} else "all"
    if mode == "always":
        use_vault = vault_available
    elif mode == "never":
        use_vault = False
    else:
        # Current/web research starts outside; retain local evidence precedence
        # for other verification and explicit personal/planner context.
        web_first = mode not in {"local", "never"} and (classification["current_information"] or classification["explicit_verification"])
        plan = planner_result.get("plan", {}) if isinstance(planner_result, dict) else {}
        self_contained_clarification = "self_contained_clarification" in (
            policy.get("policy_overrides") if isinstance(policy.get("policy_overrides"), list) else []
        )
        planner_memory = not self_contained_clarification and bool(semantic.get("needs_personal_history") or (
            plan.get("use_vault") and plan.get("primary_source") == "vault"))
        use_vault = vault_available and (personal or planner_memory or (
            mode == "local" and classification["verification_required"]))
        if policy.get("conversation_update_sufficient"):
            use_vault = False
        turn = semantic.get("turn") if isinstance(semantic.get("turn"), dict) else {}
        if (turn.get("response_objective") in {"acknowledge_update", "social_acknowledgement"}
                and not semantic.get("needs_personal_history")
                and not classification["explicit_verification"]
                and not query_words.intersection(PERSONAL_HISTORY_WORDS)):
            use_vault = False

    # Personal-fact verification belongs to the Vault. A web provider cannot
    # establish whether Chanya saw, said, or decided something, so do not turn
    # a missing local passage into an unrelated live-search request.
    external = bool(
        classification["verification_required"]
        and not classification["personal_fact_verification"]
        and search_available
        and mode not in {"local", "never"}
    )
    quiet_personal_context = bool(
        personal
        and not classification["verification_required"]
        and not classification["current_information"]
        and not classification["explicit_verification"]
        and not bool(set(_words(query)).intersection(PERSONAL_HISTORY_WORDS))
    )
    return EvidenceDecision(
        use_vault=use_vault,
        external_search=external,
        verification_required=bool(classification["verification_required"]),
        current_information=bool(classification["current_information"]),
        explicit_verification=bool(classification["explicit_verification"]),
        named_or_obscure=bool(classification["named_or_obscure"]),
        personal_context=personal,
        personal_fact_verification=bool(classification["personal_fact_verification"]),
        quiet_personal_context=quiet_personal_context,
        reason_codes=tuple(classification["reason_codes"]),
    )


def external_search_needed(
    decision: EvidenceDecision,
    *,
    vault_source_count: int = 0,
    attachment_source_count: int = 0,
) -> bool:
    """Apply evidence precedence after local retrieval has actually run."""
    if not decision.external_search:
        return False
    planner_research = "planner_external_research" in decision.reason_codes
    if attachment_source_count > 0 and not decision.current_information and not decision.explicit_verification and not planner_research:
        return False
    if vault_source_count > 0 and not decision.current_information and not decision.explicit_verification and not planner_research:
        return False
    return True


__all__ = ["EvidenceDecision", "classify_request", "decide", "external_search_needed"]
