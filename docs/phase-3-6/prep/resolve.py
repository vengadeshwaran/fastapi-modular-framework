import json, urllib.request, sys
ACC = ", ".join(["application/vnd.oci.image.index.v1+json","application/vnd.docker.distribution.manifest.list.v2+json","application/vnd.oci.image.manifest.v1+json","application/vnd.docker.distribution.manifest.v2+json"])
def get(url, headers=None, method="GET"):
    req = urllib.request.Request(url, headers=headers or {}, method=method)
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.headers, r.read()
def resolve(repo, tag):
    _, body = get(f"https://auth.docker.io/token?service=registry.docker.io&scope=repository:{repo}:pull")
    tok = json.loads(body)["token"]
    h = {"Authorization": f"Bearer {tok}", "Accept": ACC}
    hdr, body = get(f"https://registry-1.docker.io/v2/{repo}/manifests/{tag}", h)
    idx = hdr["Docker-Content-Digest"]; doc = json.loads(body)
    plats = {}
    for m in doc.get("manifests", []):
        p = m.get("platform", {})
        if p.get("architecture") in ("amd64", "arm64") and p.get("os") == "linux":
            plats[p["architecture"]] = m["digest"]
    return {"image": f"{repo}:{tag}", "index_digest": idx, "mediaType": doc.get("mediaType"), "platforms": plats}
out = [resolve(r, t) for r, t in [("library/postgres","16-bookworm"),("library/postgres","15-bookworm"),("library/postgres","18-bookworm"),("library/debian","bookworm-slim")]]
json.dump(out, open("image_digests.json","w"), indent=2); print(json.dumps(out, indent=2))
