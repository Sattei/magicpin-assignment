"""Build a transparent offline preview using the unmodified dataset generator.
A row flagged no_send is NOT a valid composed-message submission.
"""
import json
import tempfile
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from bot import compose

ROOT = Path(__file__).resolve().parent

def main():
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        subprocess.run([sys.executable,str(ROOT/'dataset/generate_dataset.py'),'--seed-dir',str(ROOT/'dataset'),'--out',str(root)],check=True)
        def read(folder, key):
            return json.loads((root/folder/f'{key}.json').read_text())
        pairs = json.loads((root/'test_pairs.json').read_text())['pairs']
        rows = []
        for pair in pairs:
            t=read('triggers',pair['trigger_id']); m=read('merchants',pair['merchant_id']); cat=read('categories',m['category_slug']); u=read('customers',pair['customer_id']) if pair.get('customer_id') else None
            result=compose(cat,m,t,u,now=datetime.fromisoformat('2026-04-26T10:30:00+00:00'))
            if result:
                rows.append({'test_id':pair['test_id'],**result})
            else:
                rows.append({'test_id':pair['test_id'],'status':'no_send','reason':'placeholder trigger lacks actual event facts' if t.get('payload',{}).get('placeholder') else 'missing eligible context'})
        output=ROOT/'submission_preview.jsonl'
        output.write_text(''.join(json.dumps(row,ensure_ascii=False)+'\n' for row in rows),encoding='utf-8')
        sent=sum('body' in row for row in rows)
        print(f'{sent}/{len(rows)} factual messages; {len(rows)-sent} no-send rows. Preview only: {output.name}')
        if sent==len(rows):
            (ROOT/'submission.jsonl').write_text(output.read_text(),encoding='utf-8')

if __name__=='__main__':
    main()
