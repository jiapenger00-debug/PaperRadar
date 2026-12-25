"""Local TF-IDF recommendations from titles and abstracts."""
from collections import Counter
from functools import lru_cache
from math import log, sqrt
import re

from discovery import search_text

WORDS = re.compile(r'[a-z][a-z0-9]+(?:\.\d+)?|[\u3400-\u9fff]+')
STOP = set("""
the of and in for to on is are it as by from a an with that this these those we our its their
at or be can not than via into has have which such when task tasks using use used also through
between across more over each how but new only while under they show paper work propose proposed
model models methods method approach approaches system systems learning based performance results
data different large state art experiments demonstrate existing recent novel two both achieve
""".split())


def tokens(text):
    for word in WORDS.findall(search_text(text)):
        if word[0] >= '\u3400':
            for i in range(len(word) - 1):
                yield word[i:i + 2]
        elif word not in STOP:
            yield word


def features(title, summary):
    words = list(tokens(title))
    counts = Counter(words * 3)
    counts.update(tokens(summary))
    # Preserve specific phrases such as "kv cache" or "action chunking".
    counts.update(f'{a} {b}' for a, b in zip(words, words[1:]) if a.isascii() and b.isascii())
    return counts


@lru_cache(maxsize=1)
def scores(records):
    """Cache only the final scores. A change to text or bookmarks invalidates the key."""
    if not any(saved for _, _, _, saved in records):
        return {}
    documents = {}
    frequency = Counter()
    for pid, title, abstract, _ in records:
        terms = features(title, abstract)
        documents[pid] = terms
        frequency.update(terms.keys())
    idf = {word: 1 + log((1 + len(records)) / (1 + count)) for word, count in frequency.items()}

    def vector(pid):
        weights = {word: (1 + log(count)) * idf[word] for word, count in documents[pid].items()}
        length = sqrt(sum(v * v for v in weights.values())) or 1
        return {word: weight / length for word, weight in weights.items()}

    # Dot product with the sum of normalized saved vectors ranks by mean cosine similarity.
    profile = Counter()
    for pid, _, _, saved in records:
        if saved:
            profile.update(vector(pid))
    ranked = {}
    for pid, _, _, saved in records:
        if saved:
            continue
        overlap = [(weight * profile[word], word) for word, weight in vector(pid).items()
                   if word in profile]
        overlap.sort(reverse=True)
        ranked[pid] = (sum(value for value, _ in overlap), [word for _, word in overlap[:3]])
    return ranked


def rank(papers, selected):
    records = tuple((p['id'], p['title'], p['summary'], p['saved']) for p in papers)
    ranked = scores(records)
    if not ranked:
        return
    # Preserve the original query rank as a tie-breaker, keeping bookmarks accessible.
    for p in selected:
        p['shared_terms'] = ranked.get(p['id'], (0, []))[1]
    selected.sort(key=lambda p: (bool(p['saved']), -ranked.get(p['id'], (0, []))[0]))
