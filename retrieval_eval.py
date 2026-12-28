"""External page-level evidence retrieval on FinQA's human-annotated development split."""

import argparse
import hashlib
import json
from pathlib import Path
from statistics import mean

from evidence_rag import build_vectors, cosine_scores, tokens
from experiment import dump


ROOT = Path(__file__).resolve().parent
SOURCE = 'https://raw.githubusercontent.com/czyssrs/FinQA/0f16e2867befa6840783e58be38c9efb9229d742/dataset/dev.json'
DIGEST = 'a847fb7e0d61a3125a1e2909852df6b89f1ee64d2c5ff1bf689e332214deee51'
SUBSET = ROOT / 'data/finqa_text.json'


def extract(path):
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != DIGEST:
        raise ValueError(f'请使用指定版本的 FinQA dev.json，下载地址为 {SOURCE}')
    data = json.loads(raw)
    pages, questions = {}, []
    for row in data:
        qa = row['qa']
        labels = qa['gold_inds']
        if not labels or not all(index.startswith('text_') for index in labels):
            continue
        page = row['filename']
        sentences = row['pre_text'] + row['post_text']
        assert pages.setdefault(page, sentences) == sentences
        gold = []
        for key, sentence in labels.items():
            position = int(key.split('_')[1])
            assert sentences[position] == sentence
            gold.append(position)
        questions.append(dict(id=row['id'], page=page, question=qa['question'], gold=sorted(gold)))
    return dict(source=SOURCE, sha256=DIGEST, split_size=len(data), pages=pages, questions=questions)


def evaluate(data):
    assert data['source'] == SOURCE and data['sha256'] == DIGEST
    pages, questions = data['pages'], data['questions']
    assert len(pages) == 132 and len(questions) == len({q['id'] for q in questions}) == 198
    indexes = {page: build_vectors([tokens(text) for text in sentences])
               for page, sentences in pages.items()}
    details = []
    for q in questions:
        scores = cosine_scores(q['question'], *indexes[q['page']])
        ranked = sorted(range(len(scores)), key=lambda i: (-scores[i], i))
        gold = set(q['gold'])
        assert gold and gold <= set(ranked)
        first = next(i for i, position in enumerate(ranked, 1) if position in gold)
        details.append(dict(id=q['id'], n=len(scores), gold=q['gold'], top3=ranked[:3],
                            first_rank=first, recall3=len(gold.intersection(ranked[:3])) / len(gold)))
    return dict(source=SOURCE, split_size=data['split_size'], questions=len(details), pages=len(pages),
                gold_sentences=sum(len(d['gold']) for d in details),
                hit1=sum(d['first_rank'] == 1 for d in details),
                hit3=sum(d['first_rank'] <= 3 for d in details),
                full3=sum(d['recall3'] == 1 for d in details),
                recall3=mean(d['recall3'] for d in details),
                mrr=mean(1 / d['first_rank'] for d in details),
                random_expected_hit1=mean(len(d['gold']) / d['n'] for d in details), details=details)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--extract', type=Path, help='可选，从指定版本的 FinQA dev.json 重建子集')
    args = parser.parse_args()
    if args.extract:
        dump(SUBSET, extract(args.extract))
    result = evaluate(json.loads(SUBSET.read_text(encoding='utf8')))
    dump(ROOT / 'results/finqa_eval.json', result)
    print({k: v for k, v in result.items() if k != 'details'})
