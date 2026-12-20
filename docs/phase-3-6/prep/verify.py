import hashlib, json, urllib.request
ACC = ", ".join(["application/vnd.oci.image.index.v1+json","application/vnd.docker.distribution.manifest.list.v2+json","application/vnd.oci.image.manifest.v1+json","application/vnd.docker.distribution.manifest.v2+json"])
bad = 0
for e in json.load(open("image_digests.json")):
    repo = e["image"].split(":")[0]
    tok = json.load(urllib.request.urlopen(f"https://auth.docker.io/token?service=registry.docker.io&scope=repository:{repo}:pull"))["token"]
    for label, dg in [("index", e["index_digest"])] + [(a, d) for a, d in e["platforms"].items()]:
        req = urllib.request.Request(f"https://registry-1.docker.io/v2/{repo}/manifests/{dg}", headers={"Authorization": f"Bearer {tok}", "Accept": ACC})
        body = urllib.request.urlopen(req, timeout=60).read()
        ok = "sha256:" + hashlib.sha256(body).hexdigest() == dg
        bad += not ok
        print(("OK  " if ok else "BAD ") + e["image"], label, dg[:19])
print("failures:", bad)
