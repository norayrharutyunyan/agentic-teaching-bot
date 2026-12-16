"""A deterministic stand-in for the local LLM so the workflow can be tested offline (no GPU, no server).
It recognises which prompt it got and returns plausible output in the expected format."""
from __future__ import annotations

import json
import re


class FakeLLM:
    def __init__(self, bad_json_first: bool = False, plan_minutes: int = 100):
        self.calls: list[str] = []
        self.bad_json_first = bad_json_first
        self.plan_minutes = plan_minutes  # deliberately wrong total to exercise the validator

    def generate(self, messages, temperature=0.3, max_tokens=1024, json_mode=False) -> str:
        user = messages[-1]["content"]
        self.calls.append(user[:80])
        if self.bad_json_first and json_mode and len(self.calls) == 2:
            return "Sure! Here is the JSON: {title: oops"  # broken -> triggers repair path
        if "You fix broken JSON" in messages[0]["content"]:
            return json.dumps({"title": "Word Embeddings", "topic": "Dense vector representations of words",
                               "summary": ["Embeddings map words to dense vectors [S1][S2]"]})
        if "Write 3-8 concise bullet points" in user:
            refs = re.findall(r"\[S(\d+)\]", user)
            return "\n".join(f"- Key idea from slide {r} [S{r}]" for r in refs[:6])
        if '"summary": [' in user:
            return '```json\n' + json.dumps({"title": "Word Embeddings",
                                             "topic": "How words are represented as dense vectors",
                                             "summary": ["One-hot vectors are sparse [S2]",
                                                         "Distributional hypothesis [S3]",
                                                         "Word2Vec skip-gram and CBOW [S5][S6]",
                                                         "Negative sampling [S7]", "GloVe [S8]"]}) + "\n```"
        if '"concepts": [' in user:
            return json.dumps({"concepts": [
                {"name": "Distributional hypothesis", "description": "Meaning from context", "slides": [3]},
                {"name": "Skip-gram", "description": "Predict context from center word", "slides": [5, 99]},
                {"name": "Negative sampling", "description": "Efficient training objective", "slides": [7]},
                {"name": "GloVe", "description": "Count-based global vectors", "slides": [8]}],
                "prerequisites": [{"name": "Linear algebra", "why": "dot products, cosine similarity"},
                                  {"name": "Softmax", "why": "skip-gram probability"}],
                "relations": [{"from": "Negative sampling", "to": "Skip-gram", "type": "is part of"}]})
        if "You are reviewing a lesson plan" in user:
            return json.dumps({"issues": ["The lecture segment is too long for undergraduates."],
                               "grounding": [{"claim": "Skip-gram predicts context words", "source": "S5"},
                                             {"claim": "GloVe fits log co-occurrence counts", "source": "S8"},
                                             {"claim": "Word2Vec was published in 2013",
                                              "source": "general knowledge"}],
                               "score": 7})
        if '"segments": [' in user and "Revise the lesson plan" not in user:
            return json.dumps(self._plan(self.plan_minutes))
        if "Revise the lesson plan" in user:
            dur = int(re.search(r"Required total duration: (\d+)", user).group(1))
            p = self._plan(dur)
            p["title"] = "Word Embeddings (revised)"
            return json.dumps(p)
        if '"queries": [' in user:
            return json.dumps({"queries": ["word2vec tutorial", "GloVe paper", "word embeddings visualization"]})
        if '"selected": [' in user:
            return json.dumps({"selected": [{"index": 1, "type": "tutorial", "justification": "Clear intro."},
                                            {"index": 42, "type": "paper", "justification": "Hallucinated index"},
                                            {"index": 2, "type": "paper", "justification": "Original paper."}]})
        if '"issues": [' in user:
            return json.dumps({"issues": ["The lecture segment is too long for undergraduates."],
                               "grounding": [{"claim": "Skip-gram predicts context words", "source": "S5"},
                                             {"claim": "GloVe fits log co-occurrence counts", "source": "S8"},
                                             {"claim": "Word2Vec was published in 2013",
                                              "source": "general knowledge"}],
                               "score": 7})
        if "professional email" in user:
            return ("Dear Professor,\n\nPlease find attached the lesson plan for Word Embeddings. It includes "
                    "timed segments, an exercise on cosine similarity and supporting links.\n\nBest regards,\n"
                    "AUA NLP Teaching Assistant Bot")
        return "OK"

    @staticmethod
    def _plan(total: int) -> dict:
        parts = [0.1, 0.35, 0.25, 0.2, 0.1]
        mins = [max(1, round(total * p)) for p in parts]
        return {
            "title": "Word Embeddings",
            "learning_objectives": ["Explain the distributional hypothesis", "Compute cosine similarity",
                                    "Compare Word2Vec and GloVe"],
            "segments": [
                {"minutes": mins[0], "title": "Hook", "type": "intro", "description": "Why vectors? [S2]", "slides": [1, 2]},
                {"minutes": mins[1], "title": "Word2Vec", "type": "lecture", "description": "Skip-gram [S5] [S77]", "slides": [5, 6, 7]},
                {"minutes": mins[2], "title": "Cosine exercise", "type": "exercise", "description": "Pairs compute similarity", "slides": [9]},
                {"minutes": mins[3], "title": "GloVe and limits", "type": "lecture", "description": "[S8][S10]", "slides": [8, 10]},
                {"minutes": mins[4], "title": "Recap", "type": "recap", "description": "Takeaways", "slides": [12]}],
            "exercises": [{"title": "Cosine similarity by hand", "task": "Compute cos(a,b) for a=(1,2), b=(2,1).",
                           "expected_answer": "4/5 = 0.8", "minutes": mins[2], "slides": [9]}],
            "examples": ["coffee vs tea contexts [S3]"],
            "recap": ["Dense vectors capture similarity [S12]"],
            "homework_or_assessment": "Train word2vec on a small Armenian corpus.",
        }
