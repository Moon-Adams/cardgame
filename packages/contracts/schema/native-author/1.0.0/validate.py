"""N2 contract review validator; run with Python and jsonschema, never modifies inputs."""
import base64, hashlib, json, re, sys, uuid
from pathlib import Path
from jsonschema import Draft202012Validator, FormatChecker

ROOT = Path(__file__).resolve().parent
def fail(msg):
    raise ValueError(msg)
def unique(items, key):
    seen = set()
    for item in items:
        v = item[key]
        if v in seen: fail("duplicate " + key + ": " + v)
        seen.add(v)
def safe_json(v):
    if isinstance(v, str):
        v.encode("utf-8", "strict")
    elif isinstance(v, bool) or v is None: pass
    elif isinstance(v, int):
        if abs(v) > 9007199254740991: fail("integer outside safe range")
    elif isinstance(v, float): fail("fractional or nonfinite number unsupported")
    elif isinstance(v, list):
        for x in v: safe_json(x)
    elif isinstance(v, dict):
        for k, x in v.items(): safe_json(k); safe_json(x)
    else: fail("non-JSON value")
def identity(pkg):
    files = [{k: x[k] for k in ("packagePath", "mediaType", "contentDigest")} for x in pkg["files"]]
    files.sort(key=lambda x:x["packagePath"].encode("utf-8"))
    payload = {k: pkg[k] for k in ("materials", "assets", "dependencies")}
    payload["files"] = files
    safe_json(payload)
    # Python Unicode code point ordering equals UTF-8 ordering for valid Unicode.
    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return "sha256:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()
def package(pkg):
    for k, key in (("materials","id"), ("assets","assetId"), ("files","packagePath")): unique(pkg[k], key)
    files = {x["packagePath"]:x for x in pkg["files"]}
    for f in pkg["files"]:
        path = f["packagePath"]
        if path.startswith("/") or "\\" in path or any(x in ("", ".", "..") for x in path.split("/")) or ":" in path: fail("unsafe path: "+path)
        try:
            raw = base64.b64decode(f["dataBase64"], validate=True)
        except Exception: fail("invalid base64: "+path)
        if base64.b64encode(raw).decode() != f["dataBase64"]: fail("noncanonical base64: "+path)
        if "sha256:"+hashlib.sha256(raw).hexdigest() != f["contentDigest"]: fail("digest: "+path)
        if f["mediaType"] == "image/png" and not raw.startswith(b"\x89PNG\r\n\x1a\n"): fail("PNG signature: "+path)
        if f["mediaType"] == "image/jpeg" and not raw.startswith(b"\xff\xd8\xff"): fail("JPEG signature: "+path)
    for a in pkg["assets"]:
        f=files.get(a["packagePath"])
        if f is None or any(a[k]!=f[k] for k in ("mediaType","contentDigest")): fail("asset/file mismatch: "+a["assetId"])
    ids={a["assetId"] for a in pkg["assets"]}
    for m in pkg["materials"]:
        appearance=m["body"].get("appearance")
        if appearance is None: continue
        if not isinstance(appearance,dict) or appearance.get("version")!="1.0.0" or not isinstance(appearance.get("forms"),list): fail("unsupported appearance")
        unique(appearance["forms"],"formId")
        for form in appearance["forms"]:
            unique(form["faces"],"faceId")
            for face in form["faces"]:
                a=face.get("style",{}).get("imageAssetId")
                if a is not None and a not in ids: fail("unknown imageAssetId: "+str(a))
    safe_json(pkg)
def main(path):
    text=Path(path).read_text(encoding="utf-8")
    def pairs(xs):
        d={}
        for k,v in xs:
            if k in d: fail("duplicate JSON key: "+k)
            d[k]=v
        return d
    obj=json.loads(text,object_pairs_hook=pairs,parse_constant=lambda x:fail("nonfinite "+x))
    typ=obj.get("format")
    schema_name={"cardgame-material-package":"material-package.schema.json","cardgame-rules-project":"rules-project.schema.json"}.get(typ)
    if not schema_name: fail("unknown format")
    schema=json.loads((ROOT/schema_name).read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    errors=list(Draft202012Validator(schema,format_checker=FormatChecker()).iter_errors(obj))
    if errors: fail("schema: "+errors[0].message)
    if typ=="cardgame-material-package": package(obj)
    else:
        unique(obj["materialImports"],"importId")
        for x in obj["materialImports"]:
            if uuid.UUID(x["importId"]).version!=4: fail("importId not UUID v4")
            package(x)
            if identity(x)!=x["contentDigest"]: fail("snapshot digest mismatch")
        safe_json(obj)
    print("PASS",path)
if __name__=="__main__":
    try: main(sys.argv[1])
    except Exception as e: print("FAIL",e,file=sys.stderr); sys.exit(1)

