import json
import time
import urllib.request
import urllib.error
import zipfile
from datetime import datetime
from pathlib import Path

ARCHIVE = "qwen-experiment-artifacts.zip"
MODEL = "gpt-oss:20b"
OLLAMA_URL = "http://localhost:11434/api/chat"

output_dir = Path(
    "gpt_oss_results_" + datetime.now().strftime("%Y%m%d_%H%M%S")
)
output_dir.mkdir()

with zipfile.ZipFile(ARCHIVE) as archive:
    datasets = {}
    for label, filename in [
        ("three_person", "fresh_three_person.jsonl"),
        ("four_person", "fresh_four_person.jsonl"),
    ]:
        matches = [name for name in archive.namelist() if name.endswith("/" + filename)]
        if len(matches) != 1:
            raise ValueError(f"Expected one {filename}; found {len(matches)}.")
        datasets[label] = [
            json.loads(line)
            for line in archive.read(matches[0]).decode("utf-8").splitlines()
            if line.strip()
        ]

results_path = output_dir / "results.jsonl"
summary = {}

for label, puzzles in datasets.items():
    correct = 0
    parseable = 0
    incomplete = 0
    errors = 0

    print(f"\n--- {label}: {len(puzzles)} puzzles ---", flush=True)

    for index, item in enumerate(puzzles, 1):
        people = list(item["solution"])
        schema = {
            "type": "object",
            "properties": {
                name: {"type": "string", "enum": ["knight", "knave"]}
                for name in people
            },
            "required": people,
            "additionalProperties": False,
        }

        prompt = (
            item["puzzle"]
            + "\n\nReturn only a JSON object mapping each person's name "
              'to either "knight" or "knave".'
        )

        payload = {
            "model": MODEL,
            "messages": [{"role": "user", "content": prompt}],
            "stream": False,
            "think": "medium",
            "format": schema,
            "options": {
                "temperature": 0,
                "num_predict": 2048,
            },
        }

        started = time.monotonic()
        record = {
            "dataset": label,
            "id": item["id"],
            "puzzle": item["puzzle"],
            "expected": item["solution"],
            "model": MODEL,
        }

        try:
            request = urllib.request.Request(
                OLLAMA_URL,
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )

            with urllib.request.urlopen(request, timeout=1800) as response:
                result = json.load(response)

            message = result.get("message", {})
            content = message.get("content", "")
            done_reason = result.get("done_reason")

            record.update({
                "response": content,
                "thinking": message.get("thinking", ""),
                "done_reason": done_reason,
                "eval_count": result.get("eval_count"),
                "prompt_eval_count": result.get("prompt_eval_count"),
            })

            if done_reason == "length":
                incomplete += 1

            try:
                parsed = json.loads(content)
                valid = (
                    isinstance(parsed, dict)
                    and set(parsed) == set(people)
                    and all(
                        isinstance(parsed[name], str)
                        and parsed[name].strip().lower() in ("knight", "knave")
                        for name in people
                    )
                )
            except (json.JSONDecodeError, TypeError):
                parsed = None
                valid = False

            if valid:
                parseable += 1
                normalized = {
                    name: parsed[name].strip().lower() for name in people
                }
                expected = {
                    name: item["solution"][name].strip().lower()
                    for name in people
                }
                is_correct = normalized == expected
                correct += int(is_correct)
            else:
                is_correct = False

            record["parseable"] = valid
            record["correct"] = is_correct
            status = "correct" if is_correct else (
                "incorrect" if valid else "unparseable"
            )

        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
            errors += 1
            record["error"] = str(exc)
            record["parseable"] = False
            record["correct"] = False
            status = f"error: {exc}"

        record["elapsed_seconds"] = round(time.monotonic() - started, 2)

        with results_path.open("a", encoding="utf-8") as file:
            file.write(json.dumps(record, ensure_ascii=False) + "\n")

        print(
            f"{index:2}/{len(puzzles)} {item['id']}: {status} "
            f"({record['elapsed_seconds']}s)",
            flush=True,
        )

    summary[label] = {
        "total": len(puzzles),
        "correct": correct,
        "parseable": parseable,
        "unparseable": len(puzzles) - parseable - errors,
        "reached_generation_limit": incomplete,
        "errors": errors,
    }

summary_path = output_dir / "summary.json"
summary_path.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")

print("\nRESULTS")
print(json.dumps(summary, indent=2))
print(f"\nIndividual responses: {results_path}")
print(f"Summary: {summary_path}")
