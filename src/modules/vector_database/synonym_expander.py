import re


class SynonymExpander:
    """
    Quản lý từ điển đồng nghĩa song ngữ Việt-Anh và mở rộng truy vấn theo vòng tròn (round-robin),
    ưu tiên cụm dài hơn và giới hạn số biến thể tối đa để tránh nghẽn CPU khi Cross-Encoder Rerank.
    """

    def __init__(self, raw_synonyms: list[str]) -> None:
        self.synonym_dict = self._build_synonym_dict(raw_synonyms)
        self._pattern: re.Pattern | None = None
        if self.synonym_dict:
            sorted_keys = sorted(self.synonym_dict.keys(), key=len, reverse=True)
            pattern_str = r"(?<!\w)(" + "|".join(map(re.escape, sorted_keys)) + r")(?!\w)"
            self._pattern = re.compile(pattern_str, re.IGNORECASE)

    @staticmethod
    def _build_synonym_dict(raw_synonyms: list[str]) -> dict[str, list[str]]:
        """Biến đổi danh sách synonym thành dictionary (hỗ trợ gộp nếu 1 từ xuất hiện ở nhiều dòng)."""
        syn_dict: dict[str, list[str]] = {}
        for line in raw_synonyms:
            terms = [t.strip().lower() for t in line.split(",") if t.strip()]
            for term in terms:
                existing = syn_dict.setdefault(term, [])
                for other in terms:
                    if other != term and other not in existing:
                        existing.append(other)
        return syn_dict

    def expand(self, query: str, max_expansion: int = 4) -> list[str]:
        """Mở rộng câu truy vấn với từ đồng nghĩa theo vòng tròn (round-robin) trên mọi cụm khớp."""
        if not self._pattern or not self.synonym_dict or max_expansion <= 1:
            return [query]

        tokens = self._pattern.split(query)
        matched_positions: list[tuple[int, list[str]]] = []
        for idx, token in enumerate(tokens):
            if not token:
                continue
            synonyms = self.synonym_dict.get(token.lower())
            if synonyms:
                matched_positions.append((idx, synonyms))

        if not matched_positions:
            return [query]

        expanded_queries = [query]
        max_syn_depth = max(len(syns) for _, syns in matched_positions)

        # Thay thế công bằng từng cụm khớp theo lượt (round-robin)
        for syn_idx in range(max_syn_depth):
            for pos, syns in matched_positions:
                if syn_idx >= len(syns):
                    continue
                variant_tokens = list(tokens)
                variant_tokens[pos] = syns[syn_idx]
                variant = "".join(variant_tokens)
                if variant not in expanded_queries:
                    expanded_queries.append(variant)
                if len(expanded_queries) >= max_expansion:
                    return expanded_queries

        # Nếu có từ 2 cụm khớp trở lên và còn ngân sách, thêm 1 biến thể thay thế đồng thời
        if len(matched_positions) >= 2 and len(expanded_queries) < max_expansion:
            all_replaced = list(tokens)
            for pos, syns in matched_positions:
                all_replaced[pos] = syns[0]
            combined = "".join(all_replaced)
            if combined not in expanded_queries:
                expanded_queries.append(combined)

        return expanded_queries
