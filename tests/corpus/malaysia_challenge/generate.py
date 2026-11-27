#!/usr/bin/env python3
"""Build deterministic, context-annotated synthetic challenge; no detector access."""
import json
from pathlib import Path

OUT = Path(__file__).resolve().parent
cases = []

def add(category, parts):
    # Each part is either literal context or (entity_type, literal text).
    text = ''
    spans = []
    for part in parts:
        if isinstance(part, tuple):
            typ, value = part
            start = len(text)
            text += value
            spans.append({'entity_type': typ, 'start': start, 'end': len(text)})
        else:
            text += part
    cases.append({'id': f'{category}-{sum(c["id"].startswith(category+"-") for c in cases)+1:03d}',
                  'text': text, 'spans': spans})

def positive(cat, prefix, kind, value, suffix='.'):
    add(cat, [prefix, (kind, value), suffix])

# Place codes selected directly from JPN, including additional state codes,
# foreign-country codes, and unknown state. Synthetic date/serial fragments.
codes = [1,2,3,4,5,6,7,8,9,10,11,12,13,14,15,16,21,25,29,30,31,33,35,39,40,44,46,49,53,57,58,59,60,61,62,63,64,65,66,67,68,71,72,74,75,76,77,78,79,82,83,84,85,86,87,88,89,90,91,92,93,98,99]
for i, pb in enumerate(codes):
    # Historical pre-2001 dates are also suitable for the old 71/72 codes.
    yy = 70 + (i % 29)
    month = 1 + (i % 12)
    day = 1 + (i % 27)
    serial = 4000 + i * 7
    raw = f'{yy:02d}{month:02d}{day:02d}{pb:02d}{serial:04d}'
    value = [f'{raw[:6]}-{raw[6:8]}-{raw[8:]}', raw,
             f'{raw[:6]} {raw[6:8]} {raw[8:]}'][i % 3]
    prefixes = ['Synthetic MyKad field: ', 'No. KP rekaan: ', 'Rekod simulasi — IC: ']
    positive('nric-place', prefixes[i % len(prefixes)], 'MY_NRIC', value)
for i, date in enumerate(['000229','040229','960229','880229']):
    positive('nric-leap', 'Synthetic NRIC: ', 'MY_NRIC', f'{date}-10-{5101+i:04d}')

# Explicitly rejected simulated identifiers, no unlabelled real personal data.
for i, date in enumerate(['010229','990229','001332','000000','930431','941131','971300','890231','850030','921231']):
    pb = '00' if i == 9 else '14'
    add('nric-invalid', [f'Rejected mock NRIC (invalid date or place code): {date}-{pb}-{6300+i:04d}.'])
for code in ['00','17','18','19','20','69','70','73','80','81','94','95','96','97']:
    add('nric-invalid', [f'Rejected mock MyKad (unlisted place code): 870524-{code}-7481.'])

# 3+7 mobile blocks; deliberately stay in known allocated prefix starts.
prefixes = ['010','012','013','014','016','017','018','019']
for i, pre in enumerate(prefixes):
    for j in range(2):
        subscriber = f'{2300000+i*731+j*19:07d}'
        if j == 0:
            number = f'{pre}-{subscriber[:3]} {subscriber[3:]}'
        else:
            number = f'+60 {pre[1:]} {subscriber}'
        positive('phone-mobile', ['Synthetic mobile: ', 'Telefon bimbit rekaan: '][j], 'MY_PHONE', number)
for i in range(4):
    sub = f'{11000000+i*12345:08d}'
    number = f'011-{sub[:4]} {sub[4:]}' if i % 2 == 0 else f'+60 11 {sub}'
    positive('phone-mobile', 'Mock mobile line: ', 'MY_PHONE', number)

# Modern full-national geographical dial strings.
areas = ['03','04','05','06','07','09','082','083','084','085','086','087','088','089']
for i, area in enumerate(areas):
    size = 8 if area == '03' else 6 if len(area) == 3 else 7
    sub = str(23000000 + i*819)[:size]
    for j in range(2):
        number = f'{area}-{sub}' if j == 0 else f'+60 {area[1:]} {sub}'
        positive('phone-fixed', ['Mock office telephone: ', 'Talian pejabat rekaan: '][j], 'MY_PHONE', number)
for pre, sub in [('011','2345678'),('012','234567'),('019','23456789'),('03','2345678'),('04','234567'),('082','23456'),('089','2345678')]:
    add('phone-invalid', [f'Rejected mock telephone (wrong length): {pre}-{sub}.'])

# New-format types; historic years are legal when new numbers are allocated retroactively.
for typ in range(1,7):
    years = [2019,2021,2024] if typ <= 3 else [2013,2018,2022]
    for j, year in enumerate(years):
        running = 73120 + typ*100 + j*13
        value = f'{year}{typ:02d}{running:06d}'
        positive('ssm-new', ['Synthetic SSM company registration: ', 'Nombor SSM rekaan: ', 'Mock entity registration number: '][j], 'MY_SSM', value)
# Legacy formats are modeled on public forms, not checked for suffix validity.
for i, digits in enumerate(['87341','318624','7214569','908137','5276138']):
    positive('ssm-old-company', 'Mock old company registration (SSM): ', 'MY_SSM', f'{digits}-{chr(65+i)}')
for i, pre in enumerate(['SA','SA','SA','SA','SA']):
    positive('ssm-old-rob', 'Mock old business registration (ROB): ', 'MY_SSM', f'{pre}{831420+i*193:07d}-{chr(75+i)}')
for i, suffix in enumerate(['LGN','LGN','LGN']):
    positive('ssm-old-llp', 'Mock legacy LLP registration: ', 'MY_SSM', f'LLP{864210+i*111:07d}-{suffix}')
for year, typ in [(2011,4),(2009,5),(2010,6),(2022,0),(2021,7),(2020,99)]:
    add('ssm-invalid', [f'Rejected mock SSM registration (year/type inconsistent): {year}{typ:02d}081741.'])

# Bounded OCR confusions: only the pictured identifier is tagged, as printed.
ocr_items = [
 ('MY_NRIC','9O0524-14-4731'), ('MY_NRIC','9I0524-14-4731'),
 ('MY_NRIC','88021O-1I-4821'), ('MY_NRIC','9705I4-12-491O'),
 ('MY_PHONE','O12-234 5687'), ('MY_PHONE','011-I102 3489'),
 ('MY_PHONE','O82-234567'), ('MY_PHONE','03-23I45678'),
 ('MY_SSM','2O2101081741'), ('MY_SSM','2018O4081742'),
 ('MY_SSM','202IO3081743'), ('MY_SSM','2019O2081744')]
for typ, value in ocr_items:
    positive('ocr', 'Simulated scanned identifier, OCR glyphs 0/O and 1/I: ', typ, value)
# Newlines internal to an otherwise complete printed entity remain in its span.
for typ, value in [('MY_NRIC','880524-14-\n4821'),('MY_NRIC','920604\n-10-4912'),
                   ('MY_PHONE','012-234\n5687'),('MY_PHONE','082-\n234567'),
                   ('MY_PHONE','+60 11 1102\n3489'),('MY_SSM','202101\n081741'),
                   ('MY_SSM','SA083\n1420-K'),('MY_SSM','LLP0864\n210-LGN')]:
    positive('linebreak', 'OCR line-wrap; simulated identifier: ', typ, value)

# Explicit semantic hard negatives: these strings are not personal data.
negatives = [
 'Invoice reference (not an identity number): 201901081741.',
 'Invoice reference (not an identity number): 880524-14-4821.',
 'Warehouse tracking code, not a telephone: 012-234 5687.',
 'Internal accounting ledger batch, not an SSM number: 202101081741.',
 'Device model, not a telephone: 082-234567.',
 'Software build version, not a company registration: 201803081741.',
 'Shipment tracking ID, not a MyKad: 930604-10-4912.',
 'Machine model identifier, not a phone: 03-23456789.',
 'Inventory SKU, not an SSM registration: 7312456-A.',
 'Internal account batch, not a phone: +60 11 11023489.',
 'Firmware version identifier, not a MyKad: 970514124910.',
 'Purchase order reference, not a phone number: 019-234 5678.',
 'Device serial tag, not an LLP registration: LLP0864210-LGN.',
 'Mock shipment tracking, not a business number: SA0831420-K.',
 'Invoice series, not a MyKad: 880210-11-4821.',
 'Meter part code, not a phone: 089-234567.',
 'Software build, not a business number: 201904081741.',
 'Account ledger sequence, not an identification number: 920604104912.',
 'Version label, not a telephone: 011-1102 3489.',
 'Parcel model tag, not a company registration: 908137-D.',
 'Internal batch: 4.7.23; inventory model: ZX-42; count 283.',
 'Receipt says paid in full; there is no identity or telephone field.',
]
for text in negatives:
    add('hard-negative', [text])
# Multi-entity example measures exact boundaries and type assignment.
add('multiple', ['Rekod rekaan — NRIC: ', ('MY_NRIC','870815-12-4739'),
                 '; pejabat: ', ('MY_PHONE','088-234567'),
                 '; SSM: ', ('MY_SSM','202103081741'), '.'])
add('multiple', ['Synthetic business: ', ('MY_SSM','201801081741'),
                 ' (old SSM number ', ('MY_SSM','7312456-A'),
                 '); telephone ', ('MY_PHONE','+60 3 23456789'), '.'])

assert len(cases) >= 100
assert len({c['id'] for c in cases}) == len(cases)
assert len({c['text'] for c in cases}) == len(cases)
for case in cases:
    previous = -1
    assert set(case) == {'id','text','spans'}
    for span in case['spans']:
        assert set(span) == {'entity_type','start','end'}
        assert span['entity_type'] in {'MY_NRIC','MY_PHONE','MY_SSM'}
        assert previous <= span['start'] < span['end'] <= len(case['text'])
        assert case['text'][span['start']:span['end']].strip() == case['text'][span['start']:span['end']]
        previous = span['end']

out = OUT / 'challenge.jsonl'
with out.open('w', encoding='utf-8', newline='\n') as f:
    for case in cases:
        f.write(json.dumps(case, ensure_ascii=True, separators=(',',':'))+'\n')
print(f'Wrote {len(cases)} cases to {out}')
