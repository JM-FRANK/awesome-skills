"""Draft directory contract: manifest, input identity, and shared task helpers."""
import filecmp,json,re,time
from pathlib import Path


def save_json(path, value):
    temporary = path.with_suffix(path.suffix + '.tmp')
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    temporary.replace(path)


def wait_for(fetch, pending, *, initial=None, timeout=1900, interval=5, on_change=None):
    """Poll with 5/10/20/30-second backoff and notify only on phase changes."""
    deadline = time.monotonic() + timeout
    state = fetch() if initial is None else initial
    previous = object()
    while True:
        phase = (state.get('status', state.get('state')), state.get('phase'))
        if phase != previous:
            if on_change is not None:
                on_change(state)
            previous = phase
        if not pending(state):
            return state
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError('Timed out waiting for completion')
        time.sleep(min(interval, remaining))
        if time.monotonic() >= deadline:
            raise TimeoutError('Timed out waiting for completion')
        state = fetch()
        interval = min(interval * 2, 30)


def finalize_result(out):
 """Normalize the primary Markdown path and inventory exported artifacts."""
 out=Path(out)
 primary=out/'markdown.md'
 if not primary.is_file() or not primary.stat().st_size:
  candidates=[p for p in out.rglob('*.md') if p!=primary and p.stat().st_size and 'raw' not in p.relative_to(out).parts]
  raw=out/'raw/markdown.md'
  if raw.is_file() and raw.stat().st_size:candidates=[raw]
  if len(candidates)!=1:raise RuntimeError('Conversion has no unique nonempty Markdown artifact')
  source=candidates[0]
  text=source.read_text(encoding='utf-8')
  # Preserve links when an engine puts its Markdown in a nested archive directory.
  if source.parent not in (out,out/'raw'):
   prefix=source.parent.relative_to(out).as_posix()+'/'
   text=re.sub(r'(!?\[[^\]]*\]\()([^):#]+)(\))',lambda m:m[1]+prefix+m[2]+m[3],text)
  primary.write_text(text,encoding='utf-8')
 if not primary.read_text(encoding='utf-8').strip():raise RuntimeError('Conversion Markdown is empty')
 excluded={'input.pdf','task.json','conversion-state.json','job.json','mineru-job.json','result.json','response.json','pdf2md-task.json','pdf2md-result.json'}
 files=[]
 for path in sorted(out.rglob('*')):
  if not path.is_file() or path.is_symlink():continue
  rel=path.relative_to(out)
  if 'raw' in rel.parts and not (rel.parts==('raw','structured_content.json')):continue
  if path.name in excluded:continue
  if path.suffix.lower() not in {'.md','.png','.jpg','.jpeg','.webp','.gif','.svg','.json'}:continue
  files.append({'path':rel.as_posix(),'bytes':path.stat().st_size})
 manifest={'markdown':'markdown.md','files':files}
 save_json(out/'result.json',manifest)
 return manifest


def result_manifest(out):
 """Reuse completed artifact inventories; read file metadata, not file contents."""
 out=Path(out)
 manifest=out/'result.json'
 if manifest.is_file() and (out/'markdown.md').is_file() and (out/'markdown.md').stat().st_size:
  saved=json.loads(manifest.read_text())
  files=saved['files']
  if all((out/item['path']).is_file() and (out/item['path']).stat().st_size==item['bytes'] for item in files):
   return {'markdown':'markdown.md','files':[{'path':item['path'],'bytes':item['bytes']} for item in files]}
 return finalize_result(out)


def check_input(pdf,out):
 """Compare a reused task's input with its saved copy."""
 pdf,out=Path(pdf),Path(out)
 saved=out/'input.pdf'
 if saved.is_file():
  matches=pdf.resolve()==saved.resolve() or filecmp.cmp(pdf,saved,shallow=False)
 else:
  raise ValueError('Saved conversion has no input copy')
 if not matches:raise ValueError('Input belongs to another conversion')
