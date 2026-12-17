"""TF-IDF retrieval baseline for Metag diff classification.

Uses the same query, documents, and validation-selected top-k cutoff as
bm25.py, scoring diffs by unigram TF-IDF (sublinear TF) dot products.
"""

from sklearn.feature_extraction.text import TfidfVectorizer

import bm25


def rank_tfidf(example: dict) -> list[int]:
    diffs = example["all_diffs"]
    vectorizer = TfidfVectorizer(sublinear_tf=True)
    documents = vectorizer.fit_transform(bm25.diff_text(d) for d in diffs)
    query = vectorizer.transform([bm25.query_text(example)])
    scores = (documents @ query.T).toarray().ravel()
    return bm25.rank_by_score(diffs, scores)


if __name__ == "__main__":
    bm25.run("tfidf", rank_tfidf, __doc__)
