"""Grouping the collected papers by what they are about.

Two separate jobs, deliberately done with different text:

  grouping  uses titles and abstracts, because an abstract carries enough
            words to tell two papers apart;
  naming    uses titles only, because abstracts are full of writing that is
            distinctive without being topical -- "strongest baselines",
            "percentage points" -- and those words crowd out the real subject.

Plain tf-idf and spherical k-means, written out longhand so the tool needs
nothing installed.
"""
import collections
import math
import re

from .store import plot_paper_rows, save_clusters, stored_clusters  # noqa: F401

# Words that say nothing about a paper's subject: scaffolding of academic
# writing, and judgements rather than topics.
STOPWORDS = set("""
the a an and or of to in for with on we this that is are as by be can from our
it its at using use used based which these their such more than not have has
was were between also been both other into when where how all any most some
via over under do does did they them there each may might could would should
here thus therefore furthermore moreover additionally overall while who whom
whose than then than been being about against among during after before through
paper papers research study studies work works approach approaches method
methods methodology model models framework frameworks system systems result
results experiment experiments evaluation evaluate evaluates evaluated propose
proposes proposed present presents presented show shows shown demonstrate
demonstrates task tasks dataset datasets data training train trained test
testing performance novel toward towards recent recently various several
different existing able achieve achieves achieved significant significantly
improve improves improved better best large small high low analysis provide
provides including include however specifically particularly scientific science
article articles literature review reviews survey surveys baseline baselines
percentage points strongest strong weak promising effective efficiency robust
simple general unified comprehensive empirical extensive higher lower greater
smaller faster slower enable enables enabling leverage leverages leveraging
exposes expose determine determines smooth tightly coupled emerged emerging
challenge challenges address addresses addressing problem problems new
important key main major minor first second third one two three many much
well good poor state-of-the-art sota prior previous future further
""".split())

WORD = re.compile(r"[a-z][a-z-]{3,}")
_SUFFIXES = (("ational", "ate"), ("izations", "ize"), ("ization", "ize"),
             ("ies", "y"), ("sses", "ss"), ("ing", ""), ("ed", ""), ("s", ""))


def stem(word):
    """Collapse the obvious word endings, so question/questions and
    video/videos stop taking two slots in a group's name.

    Applied until it stops changing: "embeddings" loses its -s to give
    "embedding", which then has to lose its -ing as well, or the singular and
    plural end up as two different words.
    """
    for _ in range(3):
        for suffix, replacement in _SUFFIXES:
            if word.endswith(suffix) and len(word) - len(suffix) >= 4:
                word = word[:-len(suffix)] + replacement
                break
        else:
            break
    return word


def tokenize(text):
    """Stems of the meaningful words, then the two-word phrases they form.
    Phrases earn their place: "world model" says far more than "world"."""
    words = [w for w in WORD.findall((text or "").lower()) if w not in STOPWORDS]
    stems = [stem(w) for w in words]
    pairs = [f"{a} {b}" for a, b in zip(stems, stems[1:]) if a != b]
    return stems + pairs


def _vectors(docs, k, min_df=4):
    """tf-idf, one sparse vector per paper, each scaled to unit length.

    Words carried by too much of the collection are dropped: in a set of papers
    about one field they are the name of the field, and they pull every group
    towards the same bland label. How much is "too much" depends on how many
    groups are being looked for -- a word that marks out one group of k can be
    expected in roughly one paper in k, so the ceiling moves with k rather than
    sitting at a fixed fraction.
    """
    n = len(docs)
    df = collections.Counter()
    for toks in docs:
        df.update(set(toks))
    cap = max(n * min(0.35, max(0.10, 1.2 / k)), min_df + 1)
    vocab = {w: i for i, w in enumerate(w for w, c in df.items() if min_df <= c <= cap)}
    idf = {vocab[w]: math.log(n / df[w]) for w in vocab}
    out = []
    for toks in docs:
        counts = collections.Counter(vocab[w] for w in toks if w in vocab)
        pairs = [(j, (1 + math.log(c)) * idf[j]) for j, c in counts.items()]
        norm = math.sqrt(sum(v * v for _, v in pairs)) or 1.0
        out.append([(j, v / norm) for j, v in pairs])
    return out, vocab


def _kmeans(vecs, k, size, iters=15):
    """Spherical k-means. Starting points are the fullest papers that are not
    already close to one another, so the same library always groups the same
    way rather than shifting between runs."""
    centroids, chosen = [], []
    for i in sorted(range(len(vecs)), key=lambda i: -len(vecs[i])):
        if len(centroids) >= k:
            break
        vi = dict(vecs[i])
        if all(sum(v * dict(vecs[c]).get(j, 0.0) for j, v in vi.items()) < 0.2
               for c in chosen):
            chosen.append(i)
            cen = [0.0] * size
            for j, v in vecs[i]:
                cen[j] = v
            centroids.append(cen)
    while len(centroids) < k:
        centroids.append([0.0] * size)

    assign = [0] * len(vecs)
    for _ in range(iters):
        moved = 0
        for i, vec in enumerate(vecs):
            best, best_sim = 0, -1.0
            for ci, cen in enumerate(centroids):
                sim = 0.0
                for j, v in vec:
                    sim += cen[j] * v
                if sim > best_sim:
                    best_sim, best = sim, ci
            if assign[i] != best:
                moved += 1
            assign[i] = best
        totals = [[0.0] * size for _ in range(k)]
        for i, vec in enumerate(vecs):
            row = totals[assign[i]]
            for j, v in vec:
                row[j] += v
        for ci in range(k):
            norm = math.sqrt(sum(x * x for x in totals[ci])) or 1.0
            centroids[ci] = [x / norm for x in totals[ci]]
        if not moved:
            break
    return assign


def _candidates(assign, k, sizes, source, n):
    """For every group, the words that are commoner inside it than outside,
    scored by how much commoner."""
    everywhere = collections.Counter()
    per_group = [collections.Counter() for _ in range(k)]
    for i, toks in enumerate(source):
        uniq = set(toks)
        everywhere.update(uniq)
        per_group[assign[i]].update(uniq)
    out = []
    for ci in range(k):
        if not sizes[ci]:
            continue
        for word, count_in in per_group[ci].items():
            if count_in < max(3, 0.07 * sizes[ci]):
                continue
            outside = everywhere[word] - count_in
            lift = ((count_in / sizes[ci]) + 0.01) / ((outside / max(n - sizes[ci], 1)) + 0.01)
            if lift < 1.6:
                continue
            shares = [per_group[x][word] / sizes[x] for x in range(k) if sizes[x]]
            if max(shares) < 1.8 * (sum(shares) / len(shares)):
                continue            # spread evenly, so it marks nothing out
            out.append((lift * (1 + 0.5 * (" " in word)), ci, word))
    out.sort(reverse=True)
    return out


def _name_groups(assign, k, label_docs, backup_docs, surface, want=4):
    """Name each group by the words that set it apart.

    Names are handed out best-score-first across all groups at once, and a word
    is only used once overall. Otherwise one strong phrase ends up in three
    names and the groups stop looking different from each other.
    """
    n = len(assign)
    sizes = [sum(1 for a in assign if a == ci) for ci in range(k)]
    picked = {ci: [] for ci in range(k) if sizes[ci]}
    used_words = set()

    for source in (label_docs, backup_docs):
        for _, ci, word in _candidates(assign, k, sizes, source, n):
            if len(picked[ci]) >= want:
                continue
            parts = set(word.split())
            if parts & used_words:
                continue
            used_words |= parts
            picked[ci].append(" ".join(
                surface[t].most_common(1)[0][0] if t in surface else t
                for t in word.split()))
        if all(len(v) >= want for v in picked.values()):
            break

    out = [{"id": ci, "size": sizes[ci],
            "label": ", ".join(words) or "(nothing distinctive)"}
           for ci, words in picked.items()]
    out.sort(key=lambda g: -g["size"])
    return out


def build_clusters(conn, k=None, min_citations=1):
    rows = plot_paper_rows(conn, min_citations)
    docs, titles, ids = [], [], []
    surface = collections.defaultdict(collections.Counter)
    for r in rows:
        body = tokenize((r["title"] or "") + ". " + (r["abstract"] or ""))
        title_words = tokenize(r["title"] or "")
        if len(body) < 10 and len({w for w in title_words if " " not in w}) < 3:
            continue
        docs.append(body)
        titles.append(title_words)
        ids.append(r["paper_id"])
        for w in WORD.findall(((r["title"] or "") + " " + (r["abstract"] or "")).lower()):
            surface[stem(w)][w] += 1

    n = len(docs)
    if k is None:
        # a handful of groups for a small collection, more as it grows
        k = max(3, min(10, round(math.sqrt(n / 12)))) if n else 3
    if n < k * 4:
        return {"clusters": [], "assigned": 0,
                "note": "not enough papers with text to group yet"}

    vecs, vocab = _vectors(docs, k)
    if len(vocab) < k * 4:
        return {"clusters": [], "assigned": 0, "note": "these papers use too few words in common"}
    assign = _kmeans(vecs, k, len(vocab))
    groups = _name_groups(assign, k, titles, docs, surface)
    save_clusters(conn, groups, list(zip(ids, assign)), (row["paper_id"] for row in rows))
    return {"clusters": groups, "assigned": n}
