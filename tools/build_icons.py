"""python tools/build_icons.py sde.zip Types.zip [other directories or zip files]"""
import json, sys, zipfile, re, hashlib, io
from pathlib import Path
from PIL import Image

def images(source):
    if source.is_dir():
        for path in source.rglob("*.png"):
            yield path.name,path.read_bytes
    else:
        with zipfile.ZipFile(source) as z:
            for name in z.namelist():
                yield Path(name).name,lambda: z.read(name)

def build(sde,sources):
    with zipfile.ZipFile(sde) as z:
        paths={r["_key"]:r["iconFile"].lower().removeprefix("res:/") for r in map(json.loads,z.open("icons.jsonl"))}
        types={r["_key"]:(r.get("iconID"),r.get("published",False),r.get("groupID")) for r in map(json.loads,z.open("types.jsonl"))}
        groups={r["_key"]:r["categoryID"] for r in map(json.loads,z.open("groups.jsonl"))}
    idx,shared,unique={},{},set()
    with zipfile.ZipFile("icons.pack","w") as pack:
        for source in sources:
            for filename,fetch in images(source):
                m=re.fullmatch(r"(\d+)_(32|64)\.png",filename)
                if not m: continue
                tid=int(m[1])
                if tid not in types or tid in idx:continue
                with Image.open(io.BytesIO(fetch())) as im:
                    if im.size not in ((32,32),(64,64)):continue
                    im=im.convert("RGBA")
                    if not im.getbbox():continue
                    im=im.resize((32,32),Image.Resampling.LANCZOS)
                    buf=io.BytesIO()
                    im.save(buf,"PNG")
                raw=buf.getvalue()
                key=hashlib.sha256(raw).hexdigest()
                if key not in unique:
                    pack.writestr(key,raw)
                    unique.add(key)
                idx[tid]=key
                icon,_,gid=types[tid]
                if icon and groups.get(gid)!=9:shared.setdefault(icon,set()).add(key)
        direct=len(idx)
        for tid,(icon,_,gid) in types.items():
            if tid not in idx and groups.get(gid)!=9 and len(shared.get(icon,()))==1:
                idx[tid]=next(iter(shared[icon]))
        if Path("../more.zip").exists():
            with zipfile.ZipFile("../more.zip") as art:
                files={i.partition("/")[2].lower():i for i in art.namelist()}
                for tid,(icon,_,gid) in types.items():
                    if tid in idx or not icon or groups.get(gid)==9:continue
                    name=files.get(paths.get(icon))
                    if not name or not name.endswith(".png"):continue
                    with Image.open(io.BytesIO(art.read(name))) as im:
                        if im.width!=im.height:continue
                        buf=io.BytesIO()
                        im.convert("RGBA").resize((32,32),Image.Resampling.LANCZOS).save(buf,"PNG")
                    raw=buf.getvalue()
                    key=hashlib.sha256(raw).hexdigest()
                    if key not in unique:
                        pack.writestr(key,raw)
                        unique.add(key)
                    idx[tid]=key
        pack.writestr("index.json",json.dumps(idx),zipfile.ZIP_DEFLATED)
        pack.writestr("categories.json",json.dumps({k:groups.get(v[2]) for k,v in types.items()}),zipfile.ZIP_DEFLATED)
    report=dict(total=len(types),direct=direct,shared_icon=len(idx)-direct,unique_images=len(unique),
                covered=len(idx),missing=len(types)-len(idx),published=sum(r[1] for r in types.values()),
                published_covered=sum(types[i][1] for i in idx),missing_ids=sorted(set(types)-set(idx)))
    Path("IconCoverage.json").write_text(json.dumps(report),encoding="utf8")
    del report["missing_ids"]
    print(report)

if __name__=="__main__":build(sys.argv[1],list(map(Path,sys.argv[2:])))
