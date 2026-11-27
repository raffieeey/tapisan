#!/usr/bin/env python3
"""Offline structural and gold-label sanity check, not a detector."""
from collections import Counter
from datetime import date
import json
import re
from pathlib import Path

path = Path(__file__).resolve().parent / 'challenge.jsonl'
rows = [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines()]
assert len(rows) >= 100
assert len({r['id'] for r in rows}) == len(rows)
assert len({r['text'] for r in rows}) == len(rows)
codes = set(range(1,17)) | set(range(21,69)) | {71,72} | set(range(74,80)) | {82} | set(range(83,94)) | {98,99}
label_counts = Counter()
group_counts = Counter()
positive_rows = negative_rows = 0
for row in rows:
    assert set(row) == {'id','text','spans'}
    assert isinstance(row['text'], str) and isinstance(row['spans'], list)
    group = row['id'].rsplit('-',1)[0]
    group_counts[group] += 1
    if row['spans']:
        positive_rows += 1
    else:
        negative_rows += 1
    end = 0
    for span in row['spans']:
        assert set(span) == {'entity_type','start','end'}
        typ, start, stop = span['entity_type'], span['start'], span['end']
        assert typ in ('MY_NRIC','MY_PHONE','MY_SSM')
        assert isinstance(start,int) and isinstance(stop,int) and end <= start < stop <= len(row['text'])
        raw = row['text'][start:stop]
        assert raw == raw.strip()
        label_counts[typ] += 1
        end = stop
        norm = raw.replace('\n','').replace(' ','').replace('-','')
        if group == 'ocr':
            norm = norm.replace('O','0').replace('I','1')
        if typ == 'MY_NRIC':
            assert re.fullmatch(r'\d{12}',norm)
            y,m,d = int(norm[:2]),int(norm[2:4]),int(norm[4:6])
            assert int(norm[6:8]) in codes
            ok = False
            for century in (1900,2000):
                try:
                    date(century+y,m,d)
                    ok = True
                except ValueError:
                    pass
            assert ok
        elif typ == 'MY_PHONE':
            if norm.startswith('+60'):
                norm = '0'+norm[3:]
            assert norm.isdigit()
            if norm.startswith('011'):
                assert len(norm) == 11
            elif norm[:3] in ('010','012','013','014','016','017','018','019'):
                assert len(norm) == 10
            elif norm.startswith('03'):
                assert len(norm) == 10
            elif norm[:3] in ('082','083','084','085','086','087','088','089'):
                assert len(norm) == 9
            else:
                assert norm[:2] in ('04','05','06','07','09') and len(norm) == 9
        else:
            if norm.isdigit():
                assert len(norm) == 12 and norm[4:6] in ('01','02','03','04','05','06')
                if norm[4:6] in ('04','05','06'):
                    assert int(norm[:4]) >= 2013
            else:
                assert (re.fullmatch(r'\d{1,7}[A-Z]',norm) or
                        re.fullmatch(r'SA\d{7}[A-Z]',norm) or
                        re.fullmatch(r'LLP\d{7}LGN',norm))
assert positive_rows and negative_rows and sum(label_counts.values()) >= 100
for group in ('nric-invalid','phone-invalid','ssm-invalid','hard-negative'):
    assert all(not r['spans'] for r in rows if r['id'].startswith(group+'-'))
print('cases:',len(rows),'positive cases:',positive_rows,'negative cases:',negative_rows)
print('span labels:',dict(sorted(label_counts.items())),'total:',sum(label_counts.values()))
print('groups:',dict(sorted(group_counts.items())))
print('Structural label and offset sanity checks passed; no detector run.')
