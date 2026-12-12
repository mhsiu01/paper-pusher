"""Compute a local latent semantic embedding and its two-dimensional t-SNE map."""
import hashlib
import json
import threading

from .store import plot_paper_rows

_lock = threading.Lock()


def project(conn, minimum):
    records = sorted((r["paper_id"], ((r["title"] or "") + " " +
                     (r["abstract"] or "")[:6000]).strip())
                     for r in plot_paper_rows(conn, minimum))
    digest = hashlib.sha256(json.dumps(records).encode()).hexdigest()
    with _lock:
        cached = conn.execute("SELECT v FROM settings WHERE k='tsne_v1'").fetchone()
        if cached:
            result = json.loads(cached[0])
            if result["digest"] == digest:
                return result
        points = coordinates(records)
        result = {"digest": digest, "points": points}
        conn.execute("INSERT OR REPLACE INTO settings(k,v) VALUES ('tsne_v1',?)",
                     (json.dumps(result),))
        conn.commit()
        return result


def coordinates(records):
    import numpy as np
    from sklearn.decomposition import TruncatedSVD
    from sklearn.feature_extraction.text import TfidfVectorizer
    from sklearn.manifold import TSNE
    from sklearn.preprocessing import normalize
    from threadpoolctl import threadpool_limits

    records = [(pid, text) for pid, text in records if text]
    if len(records) < 3:
        raise ValueError("At least three papers with text are needed for t-SNE.")
    ids, texts = zip(*records)
    with threadpool_limits(limits=2):
        vectorizer = TfidfVectorizer(ngram_range=(1, 2), stop_words="english",
                                     sublinear_tf=True, max_features=24000)
        matrix = vectorizer.fit_transform(texts)
        keep = matrix.getnnz(axis=1) > 0
        matrix = matrix[keep]
        ids = [pid for pid, usable in zip(ids, keep) if usable]
        dims = min(64, matrix.shape[0] - 1, matrix.shape[1] - 1)
        if dims < 2:
            raise ValueError("Too little distinct text for a two-dimensional projection.")
        vectors = normalize(TruncatedSVD(n_components=dims, random_state=42)
                            .fit_transform(matrix))
        xy = TSNE(n_components=2, perplexity=min(30, max(1, (len(ids)-1)/3)),
                  init="random", learning_rate="auto", max_iter=750,
                  random_state=42).fit_transform(vectors)
        if not np.isfinite(xy).all():
            raise ValueError("The projection could not be computed for this collection.")
        return {pid: [round(float(x), 5), round(float(y), 5)]
                for pid, (x, y) in zip(ids, xy)}
