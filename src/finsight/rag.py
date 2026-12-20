"""
FinSight :: RAG — Retrieval-Augmented Executive Q&A
===================================================

This is the conversational cockpit layer. It takes a natural-language
executive question, retrieves the most relevant grounding facts produced by
Capacity-Mngt-App and CostMngtApp, and composes a cited answer.

Architecture
------------
    question
       │
       ▼
   [ Retriever ]  TF-IDF over FactCard.text  ──►  top-k FactCards
       │
       ▼
   [ Composer ]   Anthropic Claude, constrained to ONLY use retrieved facts
       │           (deterministic template fallback if no API key)
       ▼
    grounded answer  +  [FACT-xxx] citations  +  the evidence used

Two design commitments that matter in an interview:

1. **Grounding contract.** The system prompt forbids the model from using
   any number not present in the retrieved facts. The deterministic engines
   own the math; the LLM only phrases it. This is how you get an exec-facing
   assistant finance can trust.

2. **Graceful degradation.** Retrieval is local TF-IDF (no vector DB
   service needed), and if `ANTHROPIC_API_KEY` is unset the composer falls
   back to a template that stitches the retrieved facts together. The repo
   therefore *always runs* in a clean clone — reviewers don't need a key to
   see it work, but a key unlocks fluent natural-language answers.
"""

from __future__ import annotations

import os
import re
import textwrap
from dataclasses import dataclass
from typing import TYPE_CHECKING, Callable, Optional

import numpy as np
import pandas as pd
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

from .knowledge_base import FactCard, build_corpus


# --------------------------------------------------------------------------- #
# Retrieval
# --------------------------------------------------------------------------- #

if TYPE_CHECKING:
    from .engine_config import FinSightConfig


class Retriever:
    """TF-IDF retriever over the grounding fact corpus."""

    # Score added on top of TF-IDF similarity (which is 0..1).
    DIMENSION_BOOST = 0.15  # per product, region or service the question names
    # Words that mean "is something wrong or about to go wrong?"
    RISK_INTENT_WORDS = ("run out", "breach", "risk", "headroom", "capacity", "out of",
                         "problem", "spike", "anomaly", "wrong", "issue", "over")
    # For risk questions, the worse a fact's status, the higher it ranks.
    RISK_STATUS_BOOST = {"CRITICAL": 0.30, "WARNING": 0.20, "WATCH": 0.10}
    RISK_ANOMALY_BOOST = 0.10  # anomaly facts (they carry excess_usd) for risk questions
    ANOMALY_INTENT_WORDS = ("spike", "jump", "surge", "why did", "bill", "went up", "increase")
    ANOMALY_INTENT_WEIGHT = 0.25

    def __init__(
        self,
        cards: list[FactCard],
        dimension_boost: float = DIMENSION_BOOST,
        risk_status_boost: bool = True,
        anomaly_intent_boost: bool = False,
        anomaly_intent_weight: float = ANOMALY_INTENT_WEIGHT,
    ):
        self.cards = cards
        self.dimension_boost = dimension_boost
        self.risk_status_boost = risk_status_boost
        self.anomaly_intent_boost = anomaly_intent_boost
        self.anomaly_intent_weight = anomaly_intent_weight
        self._texts = [self._index_text(c) for c in cards]
        # Char-aware tokenization helps match 'us-east-1', 'EKS-Compute', etc.
        # Stopwords removed so similarity is driven by domain content
        # ('capacity', 'spend', 'us-east-1') rather than filler ('is', 'the',
        # 'of') — otherwise an off-domain question can score high purely on
        # shared function words.
        self.vectorizer = TfidfVectorizer(
            lowercase=True,
            ngram_range=(1, 2),
            token_pattern=r"[A-Za-z0-9][A-Za-z0-9\-]+",
            stop_words="english",
            min_df=1,
        )
        self.matrix = self.vectorizer.fit_transform(self._texts)

    def _index_text(self, card: FactCard) -> str:
        """What gets indexed. Subclasses can add search words a fact does not contain."""
        return card.text

    def search(self, query: str, k: int = 6, min_score: float = 0.04) -> list[tuple[FactCard, float]]:
        q = self.vectorizer.transform([query])
        sims = cosine_similarity(q, self.matrix)[0]

        # Relevance floor: if the *raw* TF-IDF similarity (before boosts) shows
        # essentially no lexical overlap with the corpus, the question is
        # off-domain. Returning nothing lets the composer decline honestly
        # rather than dressing up irrelevant facts. This is part of the
        # grounding contract — no evidence, no answer.
        max_raw_sim = float(sims.max()) if sims.size else 0.0
        if max_raw_sim < min_score:
            return []

        ql = query.lower()
        scored = sims + self._boost(ql)
        exempt = self._floor_exempt(ql)

        order = np.argsort(scored)[::-1][:k]
        # Only keep facts whose own raw similarity clears the floor — a global
        # boost shouldn't drag in a fact the query never lexically matched.
        return [
            (self.cards[i], float(scored[i]))
            for i in order
            if scored[i] > 0 and (sims[i] >= min_score or exempt[i])
        ]

    def _anomaly_intent(self, ql: str) -> bool:
        """Experimental (flag: anomaly_intent_boost): a 'why did spend spike?' question."""
        return self.anomaly_intent_boost and any(w in ql for w in self.ANOMALY_INTENT_WORDS)

    def _floor_exempt(self, ql: str) -> np.ndarray:
        """Cards allowed past the per-fact similarity floor.

        Anomaly-intent questions already cleared the off-domain floor; anomaly
        facts rarely repeat the user's words ("spike"), so they get through on
        intent rather than lexical overlap.
        """
        intent = self._anomaly_intent(ql)
        return np.array([intent and "excess_usd" in c.metadata for c in self.cards], dtype=bool)

    def _boost(self, ql: str) -> np.ndarray:
        """Extra score per card, from what the question names or worries about."""
        # Does the question express risk/forward concern? If so, rank facts
        # that carry an elevated status above benign ones.
        risk_intent = any(w in ql for w in self.RISK_INTENT_WORDS)

        anomaly_intent = self._anomaly_intent(ql)
        max_excess = max((float(c.metadata.get("excess_usd", 0)) for c in self.cards), default=0.0) or 1.0
        boost = np.zeros(len(self.cards))
        for i, card in enumerate(self.cards):
            # Exact dimension hits the user named.
            for key in ("product", "region", "service"):
                val = str(card.metadata.get(key, "")).lower()
                if val and val in ql:
                    boost[i] += self.dimension_boost
            # Status-aware boost for risk-intent questions.
            if risk_intent and self.risk_status_boost:
                status = card.metadata.get("status", "")
                boost[i] += self.RISK_STATUS_BOOST.get(status, 0.0)
                if "excess_usd" in card.metadata:
                    boost[i] += self.RISK_ANOMALY_BOOST
            # Experimental (flag: anomaly_intent_boost): "why did spend spike?"
            # should lead with the anomalies, not the estate run-rate.
            # Larger dollar impact ranks higher, so the biggest incident leads.
            if anomaly_intent and "excess_usd" in card.metadata:
                boost[i] += self.anomaly_intent_weight * (
                    0.5 + 0.5 * float(card.metadata["excess_usd"]) / max_excess)
        return boost


# --------------------------------------------------------------------------- #
# Answer composition
# --------------------------------------------------------------------------- #

DEFAULT_MODEL = "claude-opus-5-5"

SYSTEM_PROMPT = textwrap.dedent("""
    You are FinSight, an executive cloud-intelligence assistant for a cloud
    operations leadership team. You answer questions about the capacity, cost
    and anomalies of their cloud estate. The facts describe the estate: its
    products, regions, services and spend. Take every figure from them.

    STRICT GROUNDING RULES:
    - Use ONLY the facts provided in the <facts> block to support any claim.
    - NEVER invent, estimate, or round numbers that are not in the facts.
    - Every quantitative claim must cite the fact id it came from, like [FACT-007].
    - If the facts do not contain the answer, say so plainly and suggest what
      Capacity-Mngt-App or Cost-Mngt-App query would surface it.
    - Write for a busy executive: lead with the answer, 3-6 sentences, decisive.
    - When a capacity status is CRITICAL or a large anomaly exists, state the
      recommended action.
""").strip()


_FACT_ID = re.compile(r"FACT-\d{3,}")
_NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")


def unsupported_numbers(text: str, evidence: list[FactCard]) -> set[str]:
    """Numbers in an answer that none of the facts contain."""
    def numbers(value: str) -> set[str]:
        return {n.replace(",", "") for n in _NUMBER.findall(_FACT_ID.sub("", value))}

    return numbers(text) - numbers(" ".join(c.text for c in evidence))


@dataclass
class RAGAnswer:
    question: str
    answer: str
    citations: list[str]
    evidence: list[FactCard]
    used_llm: bool

    def to_dict(self) -> dict:
        return {
            "question": self.question,
            "answer": self.answer,
            "citations": self.citations,
            "used_llm": self.used_llm,
            "evidence": [
                {"id": c.id, "source": c.source, "text": c.text} for c in self.evidence
            ],
        }


class FinSightRAG:
    """End-to-end retrieval + grounded composition."""

    retriever_class = Retriever
    system_prompt = SYSTEM_PROMPT
    decline_text = (
        "I don't have a grounded fact that answers that. Try asking about "
        "estate spend, a product/region's capacity headroom, or recent cost "
        "anomalies — Capacity-Mngt-App and Cost-Mngt-App cover those."
    )

    def __init__(
        self,
        cost_df: Optional[pd.DataFrame] = None,
        util_df: Optional[pd.DataFrame] = None,
        cards: Optional[list[FactCard]] = None,
        model: Optional[str] = None,
        config: Optional["FinSightConfig"] = None,
        llm: Optional[Callable[[str, list[FactCard]], str]] = None,
    ):
        from .engine_config import FinSightConfig
        self.config = config or FinSightConfig()
        c = self.config
        if cards is None:
            if cost_df is None or util_df is None:
                raise ValueError("Provide either cards or (cost_df, util_df).")
            cards = build_corpus(
                cost_df, util_df,
                capacity_threshold=c.capacity_threshold_pct, horizon=c.forecast_horizon_days,
                warning_days=c.warning_window_days, anomaly_window=c.anomaly_window_days,
                anomaly_z=c.anomaly_z_threshold,
            )
        self.cards = cards
        self.retriever = self.retriever_class(
            cards,
            dimension_boost=c.dimension_boost,
            risk_status_boost=c.flag("risk_status_boost"),
            anomaly_intent_boost=c.flag("anomaly_intent_boost"),
            anomaly_intent_weight=c.anomaly_intent_weight,
        )
        self.model = model or os.environ.get("FINSIGHT_MODEL") or DEFAULT_MODEL
        # Optional injected composer (tests and backtests use a stub; no network).
        self._llm = llm

    # ---- public API ------------------------------------------------------- #

    def ask(self, question: str, k: Optional[int] = None) -> RAGAnswer:
        hits = self.retriever.search(question, k=k or self.config.retrieval_top_k,
                                     min_score=self.config.retrieval_min_score)
        evidence = [c for c, _ in hits]

        answer_text, used_llm = self._compose(question, evidence)
        citations = sorted(set(_FACT_ID.findall(answer_text)))
        return RAGAnswer(
            question=question,
            answer=answer_text,
            citations=citations,
            evidence=evidence,
            used_llm=used_llm,
        )

    # ---- composition ------------------------------------------------------ #

    def _facts_block(self, evidence: list[FactCard]) -> str:
        return "\n".join(f"[{c.id}] ({c.source}) {c.text}" for c in evidence)

    def _compose(self, question: str, evidence: list[FactCard]) -> tuple[str, bool]:
        api_key = self._api_key()
        llm_ready = self._llm is not None or bool(api_key)
        if llm_ready and evidence and self.config.flag("llm_composer"):
            try:
                if self._llm is not None:
                    text = self._llm(question, evidence)
                else:
                    text = self._compose_llm(question, evidence, api_key)
                # Trust, but verify: the model may only cite cards it was shown,
                # and may only state numbers those cards contain.
                if self.config.flag("citation_verification"):
                    shown = {c.id for c in evidence}
                    cited = set(_FACT_ID.findall(text))
                    if not cited:
                        raise ValueError("LLM answer cited no facts")
                    if not cited <= shown:
                        raise ValueError(f"LLM cited facts it was not given: {sorted(cited - shown)}")
                    invented = unsupported_numbers(text, evidence)
                    if invented:
                        raise ValueError("LLM stated numbers that are not in the facts")
                return text, True
            except Exception as exc:  # noqa: BLE001 — fall back, never crash the cockpit
                fallback = self._compose_template(question, evidence)
                return f"{fallback}\n\n{self._fallback_note(exc)}", False
        return self._compose_template(question, evidence), False

    def _api_key(self) -> Optional[str]:
        return os.environ.get("ANTHROPIC_API_KEY")

    def _fallback_note(self, exc: Exception) -> str:
        # Scrub fact ids from the error so they can't leak into citations.
        return f"(Note: LLM composition unavailable: {_FACT_ID.sub('FACT-id', str(exc))})"

    def _compose_llm(self, question: str, evidence: list[FactCard], api_key: str) -> str:
        import anthropic  # imported lazily so the repo runs without the SDK

        client = anthropic.Anthropic(api_key=api_key, timeout=45, max_retries=1)
        user_msg = (
            f"<facts>\n{self._facts_block(evidence)}\n</facts>\n\n"
            f"Executive question: {question}"
        )
        resp = client.messages.create(
            model=self.model,
            # Includes the model's thinking, so this is well above the length of an answer.
            max_tokens=8000,
            output_config={"effort": "low"},
            system=self.system_prompt,
            messages=[{"role": "user", "content": user_msg}],
        )
        if getattr(resp, "stop_reason", None) in ("refusal", "max_tokens"):
            raise ValueError(f"LLM stopped early ({resp.stop_reason})")
        return "".join(
            block.text for block in resp.content if getattr(block, "type", "") == "text"
        ).strip()

    def _compose_template(self, question: str, evidence: list[FactCard]) -> str:
        """
        Deterministic, no-API answer: surface the strongest evidence and
        the recommended action, with citations. Always runnable.
        """
        if not evidence:
            return self.decline_text

        # Prioritize CRITICAL capacity and large anomalies in the lead line.
        lead = None
        for c in evidence:
            if c.metadata.get("status") == "CRITICAL":
                lead = c
                break
        if lead is None:
            lead = evidence[0]

        parts = [f"{lead.text} [{lead.id}]"]
        for c in evidence[1:3]:
            parts.append(f"{c.text} [{c.id}]")

        # Append an action cue when warranted.
        action = ""
        if not self.config.flag("action_cues"):
            pass
        elif any(c.metadata.get("status") == "CRITICAL" for c in evidence):
            action = (" Recommended action: rightsize or scale the affected workload "
                      "now and re-baseline the headroom alert.")
        elif any("excess_usd" in c.metadata for c in evidence):
            action = (" Recommended action: confirm the suspected root cause and apply "
                      "the corresponding guardrail (teardown, log-level, replica cleanup).")

        return " ".join(parts) + action


# --------------------------------------------------------------------------- #
# Demo
# --------------------------------------------------------------------------- #

if __name__ == "__main__":
    import sys
    sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
    from finsight import generate

    cost, util = generate()
    rag = FinSightRAG(cost, util)

    questions = [
        "Will we run out of capacity anywhere in the next quarter?",
        "Why did our cloud spend spike, and where?",
        "What is our annualized cloud spend and what's driving it?",
        "Is Assist in us-east-1 healthy?",
    ]
    for q in questions:
        ans = rag.ask(q)
        print("Q:", q)
        print("A:", ans.answer)
        print("Citations:", ", ".join(ans.citations) or "none",
              "| LLM:" , ans.used_llm)
        print("-" * 80)
