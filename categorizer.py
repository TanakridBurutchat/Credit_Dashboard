CATEGORIES = ["Food & Dining", "Shopping", "Travel & Transport", "Health & Beauty", "Installation", "Other"]


class Categorizer:
    def __init__(self):
        self.keyword_map: dict[str, list[str]] = {}

    def load_from_db(self, db):
        rows = db.get_category_keywords()
        self.keyword_map = {}
        for row in rows:
            cat = row["category"]
            kw = row["keyword"].lower()
            self.keyword_map.setdefault(cat, []).append(kw)

    def categorize(self, description: str, section: str = "usage") -> str:
        if section == "installation":
            return "Installation"
        if not description:
            return "Other"
        desc_lower = description.lower()
        for category, keywords in self.keyword_map.items():
            if any(kw in desc_lower for kw in keywords):
                return category
        return "Other"

    def categorize_batch(self, transactions: list) -> list:
        for t in transactions:
            t["category"] = self.categorize(t.get("description", ""), t.get("section", "usage"))
        return transactions
