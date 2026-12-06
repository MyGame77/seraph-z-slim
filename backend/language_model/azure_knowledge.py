import json
import re
from pathlib import Path

from knowledge import KnowledgeEngine


BASE_DIR = Path(__file__).resolve().parent
AZURE_KNOWLEDGE_DIR = BASE_DIR.parent / "azure_knowledge"


class AzureKnowledgeEngine:
    """Editable local Knowledge store copied from Azure AI; never touches its source repo."""

    COLLECTIONS = {
        "facts": ("facts/facts.json", "facts"),
        "memories": ("memories/memories.json", "memories"),
        "rules": ("rules/rules.json", "rules"),
        "filters": ("filters/filters.json", "blocked"),
    }

    def __init__(self, directory=AZURE_KNOWLEDGE_DIR):
        self.directory = Path(directory)
        self._tokenizer = KnowledgeEngine.tokenize

    def _path_and_key(self, collection):
        if collection not in self.COLLECTIONS:
            raise ValueError(f"Unknown Knowledge collection: {collection}")
        relative_path, key = self.COLLECTIONS[collection]
        return self.directory / relative_path, key

    def _read_collection(self, collection):
        path, key = self._path_and_key(collection)
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError as error:
            raise RuntimeError(f"Knowledge file is missing: {path}") from error
        except (OSError, json.JSONDecodeError) as error:
            raise RuntimeError(f"Cannot read Knowledge file {path}: {error}") from error
        records = payload.get(key) if isinstance(payload, dict) else None
        if not isinstance(records, list):
            raise RuntimeError(f"Invalid Knowledge format in {path}: expected '{key}' list.")
        return records

    def _write_collection(self, collection, records):
        path, key = self._path_and_key(collection)
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(path.suffix + ".tmp")
        temporary.write_text(
            json.dumps({key: records}, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        temporary.replace(path)

    @staticmethod
    def _filter_value(entry):
        if isinstance(entry, str):
            return entry.strip()
        if isinstance(entry, dict):
            for key in ("term", "pattern", "value", "text"):
                value = entry.get(key)
                if isinstance(value, str) and value.strip():
                    return value.strip()
        return ""

    def blocked_match(self, text):
        """Return the matching blocked term, using whole-word/phrase matching."""
        if not isinstance(text, str):
            return None
        for entry in self._read_collection("filters"):
            term = self._filter_value(entry)
            if not term:
                continue
            pattern = r"(?<!\w)" + r"\s+".join(
                re.escape(part) for part in term.split()
            ) + r"(?!\w)"
            if re.search(pattern, text, flags=re.IGNORECASE | re.UNICODE):
                return term
        return None

    def add_filter(self, term):
        term = " ".join(term.strip().split()) if isinstance(term, str) else ""
        if not term or len(term) > 100:
            raise ValueError("Filter term must contain 1–100 characters.")
        entries = self._read_collection("filters")
        if any(self._filter_value(item).casefold() == term.casefold() for item in entries):
            return False
        entries.append({"term": term, "created_by": "user"})
        self._write_collection("filters", entries)
        return True

    def remove_filter(self, term):
        entries = self._read_collection("filters")
        kept = [item for item in entries
                if self._filter_value(item).casefold() != term.casefold()]
        if len(kept) == len(entries):
            return False
        self._write_collection("filters", kept)
        return True

    def list_filters(self):
        return [self._filter_value(item) for item in self._read_collection("filters")
                if self._filter_value(item)]

    def rules_context(self):
        rules = self._read_collection("rules")
        return "\n".join(
            f"- {item['rule'].strip()}"
            for item in rules
            if isinstance(item, dict) and isinstance(item.get("rule"), str)
            and item["rule"].strip()
        )

    def add_rule(self, rule):
        rule = " ".join(rule.strip().split()) if isinstance(rule, str) else ""
        if not rule or len(rule) > 1000:
            raise ValueError("Rule must contain 1–1000 characters.")
        records = self._read_collection("rules")
        if any(isinstance(x, dict) and x.get("rule", "").casefold() == rule.casefold()
               for x in records):
            return False
        records.append({"id": f"user-rule-{len(records) + 1}", "rule": rule})
        self._write_collection("rules", records)
        return True

    def list_rules(self):
        return [x["rule"] for x in self._read_collection("rules")
                if isinstance(x, dict) and isinstance(x.get("rule"), str)]

    def remove_rule(self, rule):
        records = self._read_collection("rules")
        kept = [x for x in records if not (
            isinstance(x, dict) and isinstance(x.get("rule"), str)
            and x["rule"].casefold() == rule.casefold()
        )]
        if len(kept) == len(records):
            return False
        self._write_collection("rules", kept)
        return True

    @staticmethod
    def _normalise(value):
        return re.sub(r"\W+", " ", value.casefold()).strip()

    @classmethod
    def _similarity(cls, first, second):
        left = set(KnowledgeEngine.tokenize(first))
        right = set(KnowledgeEngine.tokenize(second))
        if not left or not right:
            return 0.0
        return len(left & right) / len(left | right)

    @classmethod
    def _find_duplicate(cls, records, subject, information):
        """Find exact or very close facts without merging unrelated topics."""
        normal = cls._normalise(information)
        for existing in records:
            if not isinstance(existing, dict):
                continue
            old_information = str(existing.get("information", existing.get("content", "")))
            old_subject = str(existing.get("subject", existing.get("topic", "")))
            if cls._normalise(old_information) == normal:
                return existing
            topic_similarity = cls._similarity(old_subject, subject)
            content_similarity = cls._similarity(old_information, information)
            if topic_similarity >= 0.50 and content_similarity >= 0.78:
                return existing
        return None

    def add_fact(self, subject, information, source="user-provided", verified=False):
        subject = " ".join(subject.strip().split()) if isinstance(subject, str) else ""
        information = " ".join(information.strip().split()) if isinstance(information, str) else ""
        if not subject or len(subject) > 100:
            raise ValueError("Topic must contain 1–100 characters.")
        if not information or len(information) > 2000:
            raise ValueError("Fact must contain 1–2000 characters.")
        blocked = self.blocked_match(subject + " " + information)
        if blocked:
            raise ValueError(f"That fact matches the active filter '{blocked}'.")
        records = self._read_collection("facts")
        duplicate = self._find_duplicate(records, subject, information)
        if duplicate is not None:
            return duplicate, False
        record = {
            "subject": subject,
            "information": information,
            "source": source,
            "verified": bool(verified),
        }
        records.append(record)
        self._write_collection("facts", records)
        return record, True

    def add_memory(self, subject, information, source="user-provided"):
        subject = " ".join(subject.strip().split()) if isinstance(subject, str) else ""
        information = " ".join(information.strip().split()) if isinstance(information, str) else ""
        if not subject or len(subject) > 100 or not information or len(information) > 2000:
            raise ValueError("Memory needs a topic (1–100 chars) and text (1–2000 chars).")
        blocked = self.blocked_match(subject + " " + information)
        if blocked:
            raise ValueError(f"That memory matches the active filter '{blocked}'.")
        records = self._read_collection("memories")
        duplicate = self._find_duplicate(records, subject, information)
        if duplicate is not None:
            return duplicate, False
        record = {"subject": subject, "information": information, "source": source}
        records.append(record)
        self._write_collection("memories", records)
        return record, True

    def search(self, query, limit=5, min_score=0.35):
        if limit <= 0 or not isinstance(query, str) or not query.strip():
            return []
        if self.blocked_match(query):
            return []
        query_concepts = self._tokenizer(query)
        if not query_concepts:
            return []

        records = []
        for index, item in enumerate(self._read_collection("facts"), start=1):
            if not isinstance(item, dict):
                continue
            subject, information = item.get("subject"), item.get("information")
            if not isinstance(subject, str) or not isinstance(information, str):
                continue
            if self.blocked_match(subject + " " + information):
                continue
            records.append({
                "id": index, "topic": subject, "content": information,
                "source": item.get("source", "Knowledge"),
                "verified": item.get("verified", "not specified"), "kind": "fact",
            })

        for index, item in enumerate(self._read_collection("memories"), start=1):
            if not isinstance(item, dict):
                continue
            subject = item.get("subject", item.get("topic", "Memory"))
            information = item.get("information", item.get("content", item.get("memory")))
            if not isinstance(subject, str) or not isinstance(information, str):
                continue
            if not information.strip() or self.blocked_match(subject + " " + information):
                continue
            records.append({
                "id": index, "topic": subject, "content": information,
                "source": item.get("source", "Knowledge memory"),
                "verified": "not specified", "kind": "memory",
            })

        ranked = []
        for record in records:
            topic_tokens = self._tokenizer(record["topic"])
            content_tokens = self._tokenizer(record["content"])
            matched = query_concepts & (topic_tokens | content_tokens)
            if not matched:
                continue
            score = len(matched) / len(query_concepts)
            if query_concepts & topic_tokens:
                score += 0.20
            if record["topic"].casefold() in query.casefold():
                score += 0.10
            if score >= min_score:
                ranked.append((score, record))
        ranked.sort(key=lambda pair: (-pair[0], str(pair[1]["id"])))
        return [record for _, record in ranked[:limit]]

    def list_records(self):
        result = []
        for collection, prefix in (("facts", "F"), ("memories", "M")):
            for index, item in enumerate(self._read_collection(collection), start=1):
                if not isinstance(item, dict):
                    continue
                topic = item.get("subject", item.get("topic", "Memory"))
                content = item.get("information", item.get("content", item.get("memory", "")))
                if isinstance(content, str):
                    result.append((f"{prefix}{index}", str(topic), content))
        return result

    def delete_record(self, record_id):
        record_id = record_id.strip().upper()
        if len(record_id) < 2 or record_id[0] not in {"F", "M"} or not record_id[1:].isdigit():
            return False
        collection = "facts" if record_id[0] == "F" else "memories"
        records = self._read_collection(collection)
        index = int(record_id[1:]) - 1
        if index < 0 or index >= len(records):
            return False
        records.pop(index)
        self._write_collection(collection, records)
        return True

    def count_facts(self):
        return len(self._read_collection("facts"))

    def count_memories(self):
        return len(self._read_collection("memories"))
