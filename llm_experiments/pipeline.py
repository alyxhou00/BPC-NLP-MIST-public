"""
Linguistic puzzle solver pipeline using OpenRouter API.
Import and call do_task / do_task_pipeline from main.py.


## Example usage of do_task and do_task_pipeline ##
# Single problem by index
# do_task(df, TaskSelector.by_index(2), model=Model.GPT_4O, use_cache=IS_USING_CACHE)

# Single problem by dataset ID
# do_task(df, TaskSelector.by_id("012003040400"), use_cache=IS_USING_CACHE, show_prompt=True)

# Range of problems
# do_task_pipeline(df, TaskSelector.by_index(*range(3)), use_cache=IS_USING_CACHE)

# All problems in a language
# do_task_pipeline(df, TaskSelector.by_field_contains("task_lang", "ady_Latn"), use_cache=IS_USING_CACHE)
"""

import ast
import enum
import os
import re
import pathlib
import sys

import pandas as pd
import requests
from dotenv import load_dotenv

from task_selector import TaskSelector

sys.path.insert(0, str(pathlib.Path(__file__).parent.parent))
from llm_cache import LLMCache

load_dotenv()

API_KEY = os.getenv("OPENROUTER_API_KEY")
API_URL = "https://openrouter.ai/api/v1/chat/completions"


class Model(str, enum.Enum):
    # Experiment models
    GPT_4O = "openai/gpt-4o"
    GEMINI_25_PRO = "google/gemini-2.5-pro"
    # Default cost-effective model (not part of the experiment)
    GPT_4O_MINI = "openai/gpt-4o-mini"
    # Experimental
    GPT_54 = "openai/gpt-5.4"


class Effort(str, enum.Enum):
    """
    OpenRouter unified reasoning-effort levels (passed as ``reasoning.effort``).
    ``NONE`` disables reasoning entirely; ``MINIMAL`` requests the smallest
    reasoning budget the model allows (use this to keep Gemini 2.5 Pro cheap,
    since it always does *some* thinking and cannot be fully disabled).
    See https://openrouter.ai/docs/guides/best-practices/reasoning-tokens
    """
    NONE = "none"
    MINIMAL = "minimal"
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    XHIGH = "xhigh"


DEFAULT_MODEL = Model.GPT_4O_MINI

_cache = LLMCache(pathlib.Path(__file__).parent / ".llm_cache")

SYSTEM_PROMPT = (
    "Solve the following linguistic puzzle with the help of the given context. "
    "The last line of your response should only contain the solution formatted strictly "
    "as a valid Python list of strings, for example: ['answer1', 'answer2', 'answer3']. "
    "If multiple answers are possible for a blank, put them in a nested list, "
    "for example, if blank 2 requires more than one answer, use: "
    "['answer1', ['answer2a', 'answer2b']]. Do not split a full sentence or a submission for an item into lists."
    "Do not include any prefixes, question numbers, "
    "or extra text inside the list elements or on the last line. "
)

TASK_TYPE_SPECIFIC_PROMPTS = {
    "translation": "",
    "match_letters": "Your answer must be a list of ONLY the single letter labels (e.g. ['A', 'B', 'C']). Do not output the words or their meanings — only the letters.",
    "fill_blanks": "In each item of your list, include only the word to be filled into the blank",
    "editing": "",
    "classification": "",
    "other": "",
    "text_to_num": "",
    "num_to_text": ""
}

# ---------------------------------------------------------------------------
# API
# ---------------------------------------------------------------------------

def _build_payload(messages: list[dict], model: Model | str,
                   effort: Effort | str | None) -> dict:
    """
    Assemble the request/cache payload. When *effort* is None the ``reasoning``
    field is omitted entirely, so the payload (and thus the cache key) stays
    byte-for-byte identical to the pre-effort behaviour -- i.e. effort=None is a
    no-op relative to the pre-edit code: same request sent to the model (same
    behaviour) AND the same cache key (existing cached responses still hit;
    nothing is invalidated or re-requested). The reasoning field is only sent,
    and the cache key only changes, when an explicit Effort value is passed.
    """
    payload = {"model": model, "messages": messages, "temperature": 0}
    if effort is not None:
        # Effort is a str-Enum, so it serialises to its plain string value in
        # both the cache key (json.dumps) and the request body (requests).
        payload["reasoning"] = {"effort": effort}
    return payload


def chat_completion(messages: list[dict], model: Model | str = DEFAULT_MODEL,
                    use_cache: bool = True,
                    effort: Effort | str | None = None,
                    max_tokens: int | None = None) -> tuple[dict, bool]:
    """
    Returns (response_json, from_cache).
    Skips the API call and returns the cached response when one exists.

    *effort* controls OpenRouter's unified reasoning effort. Leave it None
    (default) to send no reasoning field at all -- the historical behaviour,
    which keeps GPT-4o and every existing cache entry untouched. Pass an
    ``Effort`` value (e.g. ``Effort.MINIMAL`` for Gemini, ``Effort.NONE`` to
    disable reasoning) to control it explicitly.

    *max_tokens* is a fallback output cap used ONLY to recover from an HTTP 402.
    The normal request never sends ``max_tokens`` (so the cache key for every
    already-cached task is unchanged). OpenRouter's affordability check rejects
    long-prompt tasks because it reserves credit for the model's *default* max
    output (65536 for Gemini 2.5 Pro); on a 402 we retry once with this explicit,
    affordable cap. The capped success is cached under its own key, and that key
    is checked up-front on later runs so we don't re-trigger the 402 every time.
    """
    payload = _build_payload(messages, model, effort)
    key = _cache.key(payload)
    if use_cache:
        cached = _cache.load(key)
        if cached is not None:
            print(f"[cache] Retrieved: {key[:12]}...")
            return cached, True

    # A previous run may only have been able to complete this task under the
    # capped payload (the uncapped request 402s). That success lives under a
    # different key -- check it before hitting the network.
    capped_payload = capped_key = None
    if max_tokens is not None:
        capped_payload = {**payload, "max_tokens": max_tokens}
        capped_key = _cache.key(capped_payload)
        if use_cache:
            cached = _cache.load(capped_key)
            if cached is not None:
                print(f"[cache] Retrieved (capped): {capped_key[:12]}...")
                return cached, True

    response = requests.post(
        url=API_URL,
        headers={"Authorization": f"Bearer {API_KEY}"},
        json=payload,
    )
    # OpenRouter returns 402 when the key can't afford the worst-case cost
    # (prompt + default max output). Retry once with an explicit, affordable cap.
    if response.status_code == 402 and capped_payload is not None:
        print(f"[retry] HTTP 402 on {key[:12]}...; retrying with "
              f"max_tokens={max_tokens}.", file=sys.stderr)
        response = requests.post(
            url=API_URL,
            headers={"Authorization": f"Bearer {API_KEY}"},
            json=capped_payload,
        )
        key = capped_key  # cache the capped result under its own key
    if not response.ok:
        raise RuntimeError(f"HTTP {response.status_code}: {response.text}")
    response.raise_for_status()
    try:
        response_json = response.json()
    except Exception as e:
        raise RuntimeError(
            f"API response was not valid JSON ({e}).\nRaw response:\n{response.text[:1000]}"
        ) from e

    choice = response_json.get("choices", [{}])[0]
    content = choice.get("message", {}).get("content")
    if choice.get("error") or choice.get("finish_reason") is None or not content:
        print(f"[cache] Ignored (error={choice.get('error')}, "
              f"finish_reason={choice.get('finish_reason')}, "
              f"content={'empty' if not content else 'ok'}): {key[:12]}...", file=sys.stderr)
    elif use_cache:
        _cache.save(key, response_json)
        print(f"[cache] Saved: {key[:12]}...")

    return response_json, False


# ---------------------------------------------------------------------------
# Parsing
# ---------------------------------------------------------------------------

def parse_list_from_string(s: str) -> list:
    """
    Parse the last line of the LLM response as a Python list.
    Falls back to JSON parsing when apostrophes inside strings break ast.literal_eval.
    """
    s = s.strip()
    if not s:
        return []
    # Strip brackets to inspect inner content
    inner = s[1:-1].strip() if (s.startswith("[") and s.endswith("]")) else s

    # Add quotes if inner content is not quoted (and not a nested list)
    if inner and not re.match(r'^[\'"\[]', inner):
        print(f"Warning: unquoted content, got: {inner!r}. Wrapping with quotes.", file=sys.stderr)
        inner = f"'{inner}'"
        s = inner

    # Add opening/closing bracket individually if either is missing
    if not s.startswith("["):
        print(f"Warning: missing opening bracket, got: {s!r}. Adding [.", file=sys.stderr)
        s = f"[{s}"
    if not s.endswith("]"):
        print(f"Warning: missing closing bracket, got: {s!r}. Adding ].", file=sys.stderr)
        s = f"{s}]"

    # Add closing quote if the last item is missing it (e.g. ['a', 'b] → ['a', 'b'])
    # Matches if ] is not preceded (modulo whitespace -- pretty-printed/multi-line
    # lists put the closing bracket on its own line) by a closing quote or
    # closing bracket (nested list).
    if re.search(r"[^'\"}\]\s]\s*\]$", s, re.DOTALL):
        print(f"Warning: missing closing quote before ], got: {s!r}. Adding quote.", file=sys.stderr)
        s = s[:-1] + "']"
    try:
        return ast.literal_eval(s)
    except (ValueError, SyntaxError):
        try:
            # (?<=\w)'(?=\w) matches an apostrophe flanked by word characters on both sides
            # (e.g. axe's → axe\'s), leaving string-delimiter quotes untouched.
            escaped = re.sub(r"(?<=\w)'(?=\w)", r"\\'", s)
            return ast.literal_eval(escaped)
        except (ValueError, SyntaxError):
            print(f"Error: failed to parse LLM answer as a list (unrecoverable) — "
                  f"substituting [] for evaluation: {s!r}", file=sys.stderr)
            return []


# ---------------------------------------------------------------------------
# LLMResponse Class
# ---------------------------------------------------------------------------

class LLMResponse:
    """
    This flattens/simplfies the raw API JSON response into a more simplified format
    """
    def __init__(self, response_json: dict, from_cache: bool = False):
        message = response_json["choices"][0]["message"]
        usage = response_json["usage"]

        self.content: str = message.get("content") or ""
        self.reasoning: str | None = message.get("reasoning")
        self.original_cost: float = usage.get("cost", 0)
        self.from_cache: bool = from_cache
        # cost charged this run: 0 if served from cache
        self.cost: float = 0.0 if from_cache else self.original_cost
        choice = response_json["choices"][0]
        self.is_error: bool = bool(choice.get("error") or choice.get("finish_reason") is None)
        if not self.content:
            print("Warning: model returned empty content.", file=sys.stderr)

    @property
    def final_answer(self) -> str:
        # Scan lines from the end for the last one that looks like the start of
        # a list ("[..."). Models sometimes pretty-print or code-fence the answer
        # across multiple lines, e.g.:
        #     ```python
        #     [
        #         'a', 'b'
        #     ]
        #     ```
        # so a single matching line isn't necessarily the *whole* answer — keep
        # accumulating subsequent lines until the brackets balance into a
        # complete literal (stopping early at a closing code fence, just in case).
        lines = self.content.split("\n")
        for i in range(len(lines) - 1, -1, -1):
            stripped = lines[i].strip()
            if not stripped.startswith("["):
                continue
            collected = [stripped]
            depth = stripped.count("[") - stripped.count("]")
            j = i + 1
            while depth > 0 and j < len(lines):
                nxt = lines[j]
                if nxt.strip().startswith("```"):
                    break  # don't swallow a closing code fence into the literal
                collected.append(nxt.rstrip())
                depth += nxt.count("[") - nxt.count("]")
                j += 1
            return "\n".join(collected).strip()
        return self.content.split("\n")[-1].strip()

    @property
    def llm_parsed_answer(self) -> list[str]:
        return parse_list_from_string(self.final_answer)


# ---------------------------------------------------------------------------
# Display
# ---------------------------------------------------------------------------

def _print_result(llm_response: LLMResponse, true_answer: list,
                  show_reasoning: bool = False, show_content: bool = True) -> None:
    if show_content:
        print("CONTENT:")
        print(llm_response.content)
        print()
    else:
        n_lines = (llm_response.content.count("\n") + 1) if llm_response.content else 0
        print(f"[Content: {n_lines} lines — pass show_content=True to expand]")
        print()
    if show_reasoning:
        print("REASONING:")
        print(llm_response.reasoning)
        print()
    elif llm_response.reasoning:
        n_lines = llm_response.reasoning.count("\n") + 1
        print(f"[Reasoning: {n_lines} lines — pass show_reasoning=True to expand]")
        print()
    print("LLM's FINAL ANSWER (parsed):")
    print(llm_response.llm_parsed_answer)
    print("ACTUAL ANSWER:")
    print(true_answer)
    print()
    if llm_response.from_cache:
        print(f"Cost: $0.00 (cached; original: ${llm_response.original_cost:.5f})")
    elif llm_response.is_error:
        print("Cost: unknown (request failed — reasoning tokens may have been charged)")
    else:
        print(f"Cost: ${llm_response.cost:.5f} USD")
    print("-" * 60)


# ---------------------------------------------------------------------------
# Problem runners
# ---------------------------------------------------------------------------

def do_task(df: pd.DataFrame, selector: TaskSelector, model: Model | str = DEFAULT_MODEL,
            use_cache: bool = True, show_prompt: bool = False,
            show_reasoning: bool = False, show_content: bool = True,
            effort: Effort | str | None = None,
            max_tokens: int | None = None) -> tuple:
    """Run a single problem chosen by *selector* (must resolve to exactly one row)."""
    indices = selector.resolve(df)
    if len(indices) != 1:
        raise ValueError(
            f"do_task requires exactly one problem; selector resolved {len(indices)} rows"
        )
    index = indices[0]
    row = df.iloc[index]
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT + TASK_TYPE_SPECIFIC_PROMPTS[row['task_type']]},
        {"role": "user", "content": row["context"] + "\n\n" + row["query"]},
    ]
    print(f"ID:         {row['id']}")
    print(f"Task Type:  {row['task_type']}  |  eval: {row['eval_type']}")
    print(f"Language:   {row['task_lang']}  |  instr: {row['instr_lang']}")
    print()
    if show_prompt:
        print("SYSTEM PROMPT:")
        print(messages[0]["content"])
        print()
        print("USER PROMPT:")
        print(messages[1]["content"])
        print()

    response_json, from_cache = chat_completion(messages, model=model, use_cache=use_cache,
                                                effort=effort, max_tokens=max_tokens)
    llm_response = LLMResponse(response_json, from_cache=from_cache)
    if not llm_response.llm_parsed_answer:
        # Purge unusable responses from the cache regardless of whether they
        # were just freshly written (chat_completion can only validate the API
        # envelope, not whether the content actually parses) or loaded from a
        # pre-existing entry — otherwise a garbage answer gets "frozen" in and
        # replayed on every future run. Purging forces a fresh retry next time.
        base_payload = _build_payload(messages, model, effort)
        # Purge both the uncapped key and (if a fallback cap is in play) the
        # capped key, since a 402-recovered response is cached under the latter.
        purge_keys = [_cache.key(base_payload)]
        if max_tokens is not None:
            purge_keys.append(_cache.key({**base_payload, "max_tokens": max_tokens}))
        deleted = any(_cache.delete(k) for k in purge_keys)
        key = purge_keys[0]
        origin = "cache hit" if from_cache else "freshly saved response"
        print(f"[cache] {'Purged' if deleted else 'Purge failed (not found)'}: {key[:12]}... "
              f"({origin}; answer failed to parse — will retry on next run)", file=sys.stderr)
    true_answer = row["answer"]
    _print_result(llm_response, true_answer,
                  show_reasoning=show_reasoning, show_content=show_content)
    return row, response_json, llm_response, true_answer


# ---------------------------------------------------------------------------
# Pipeline
# ---------------------------------------------------------------------------

def do_task_pipeline(df: pd.DataFrame, selector: TaskSelector, model: Model | str = DEFAULT_MODEL,
                     use_cache: bool = True, show_reasoning: bool = False,
                     show_content: bool = True,
                     effort: Effort | str | None = None,
                     max_tokens: int | None = None) -> dict[int, dict]:
    """Run every problem chosen by *selector* and return a results dict keyed by index."""
    indices = selector.resolve(df)
    results = {}
    api_cost = 0.0
    cache_hits = 0
    for i in indices:
        print(f"\n{'=' * 60}")
        print(f"Task {i}  (id={df.iloc[i]['id']})")
        print(f"{'=' * 60}")
        try:
            row, response_json, llm_response, true_answer = do_task(
                df, TaskSelector.by_index(i), model=model, use_cache=use_cache,
                show_reasoning=show_reasoning, show_content=show_content,
                effort=effort, max_tokens=max_tokens
            )
        except Exception as e:
            # Hard failures (timeouts, HTTP errors, etc.) -- record a stub entry
            # marked is_error=True rather than silently dropping the task, so the
            # evaluator can report it while excluding it from accuracy/chrF
            # (it's a request failure, not a wrong answer from the model).
            print(f"Error on task {i} (id={df.iloc[i]['id']}): {e} — "
                  f"recording as errored (excluded from scoring).", file=sys.stderr)
            row = df.iloc[i]
            results[i] = {
                "id": row["id"],
                "model": model,
                "task_type": row["task_type"],
                "eval_type": row["eval_type"],
                "translation_direction": row.get("translation_direction", "n/a"),
                "llm_answer": [],
                "true_answer": row["answer"],
                "is_error": True,
            }
            continue
        api_cost += llm_response.cost
        if llm_response.from_cache:
            cache_hits += 1
        results[i] = {
            "id": row["id"],
            "model": model,
            "task_type": row["task_type"],
            "eval_type": row["eval_type"],
            "translation_direction": row.get("translation_direction", "n/a"),
            "llm_answer": llm_response.llm_parsed_answer,
            "true_answer": true_answer,
            # Marks API-level failures (error response / missing finish_reason,
            # e.g. timeouts) -- evaluator excludes these from accuracy/chrF
            # denominators since they reflect request failures, not wrong answers.
            "is_error": llm_response.is_error,
            # original_cost is the cost of the first (non-cached) API call, even
            # when this run served the response from cache (cost=0). Storing it
            # here means saved result files always carry the true API spend.
            "cost": llm_response.original_cost,
        }
    print(f"\nAPI cost this run: ${api_cost:.5f} USD "
          f"({cache_hits}/{len(indices)} served from cache).")
    return results
