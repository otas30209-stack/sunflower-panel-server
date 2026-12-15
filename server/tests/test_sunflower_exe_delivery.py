import base64
import hashlib
import json
import sys
import tempfile
from pathlib import Path

from Crypto.Cipher import AES
from Crypto.Hash import SHA256
from Crypto.PublicKey import RSA
from Crypto.Signature import pss


SERVER_DIR = Path(__file__).resolve().parents[1]
ADMIN_DIR = Path.home() / "Desktop" / "11"
sys.path[:0] = [str(SERVER_DIR), str(ADMIN_DIR)]

import server  # noqa: E402
from release_admin import sign_release_bundle  # noqa: E402


def b64url(raw):
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def test_full_sunflower_exe_delivery_roundtrip():
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        server.PYTHON_LICENSES_FILE = root / "python_licenses.json"
        server.PYTHON_BUNDLE_FILE = root / "python_bundle.json"
        server.PYTHON_LICENSES_FILE.write_text("{}", encoding="utf-8")
        server.PYTHON_BUNDLE_FILE.write_text("{}", encoding="utf-8")
        server.REMOTE_STATE_KEYS = {}
        server.ADMIN_TOKEN = "test-admin"
        server.python_auth_challenges.clear()
        server.python_sessions.clear()

        source = "// ==UserScript==\n// @version 2.0.29\n// @match https://sunflower-land.com/*\n// ==/UserScript==\n(()=>{window.__SUN_TEST__=true})();"
        bundle = sign_release_bundle({
            "version": "2.0.29",
            "source": source,
            "brain_catalog": {"sunflower_runtime": {"kind": "self-contained-browser-engine"}},
            "runtime_contract": {
                "mode": "local-web-bot-v1",
                "product": "sunflower",
                "target_url": "https://sunflower-land.com/",
                "allowed_hosts": ["sunflower-land.com", "www.sunflower-land.com"],
            },
        }, "sunflower")

        client = server.app.test_client()
        created = client.post("/admin/python-license/create", json={"client_name": "Test"}, headers={"X-Admin-Token": "test-admin"})
        assert created.status_code == 200
        license_key = created.get_json()["encrypted_license"]
        listed = client.get("/admin/python-licenses", headers={"X-Admin-Token": "test-admin"})
        assert listed.status_code == 200
        assert listed.get_json()["licenses"][0]["encrypted_license"] == license_key
        duplicate = client.post("/admin/python-license/create", json={
            "client_name": "Duplicate", "encrypted_license": license_key,
        }, headers={"X-Admin-Token": "test-admin"})
        assert duplicate.status_code == 409
        tampered = dict(bundle)
        tampered["source"] = source + "\n// tampered"
        rejected = client.post("/admin/python-bot", json={"bundle": tampered}, headers={"X-Admin-Token": "test-admin"})
        assert rejected.status_code == 400
        published = client.post("/admin/python-bot", json={"bundle": bundle}, headers={"X-Admin-Token": "test-admin"})
        assert published.status_code == 200, published.get_json()

        device_id = hashlib.sha256(b"device").hexdigest()
        disk_hwid = hashlib.sha256(b"disk").hexdigest()
        fragment = hashlib.sha256(b"fragment").digest()
        commitment = hashlib.sha256(fragment).hexdigest()
        challenge = client.post("/api/python/auth/challenge", json={"product": "sunflower", "device_id": device_id}).get_json()
        key = RSA.generate(3072)
        proof = {
            "challenge": challenge["challenge"],
            "challenge_id": challenge["challenge_id"],
            "client_version": "1.0.0-nexus-ultimate",
            "device_id": device_id,
            "fragment_commitment": commitment,
            "product": "sunflower",
        }
        proof_raw = json.dumps(proof, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode()
        public = key.publickey()
        auth = client.post("/api/python/auth", json={
            "license_key": license_key,
            "product": "sunflower",
            "fragment_commitment": commitment,
            "client_version": "1.0.0-nexus-ultimate",
            "device_id": device_id,
            "disk_hwid": disk_hwid,
            "device_name": "Test PC",
            "challenge_id": challenge["challenge_id"],
            "device_public_key": public.export_key().decode(),
            "device_key_id": hashlib.sha256(public.export_key(format="DER")).hexdigest(),
            "proof_payload": b64url(proof_raw),
            "proof_signature": base64.b64encode(pss.new(key, salt_bytes=32).sign(SHA256.new(proof_raw))).decode(),
        })
        assert auth.status_code == 200, auth.get_json()
        token = auth.get_json()["session_token"]
        ticket = client.post("/api/python/update-ticket", json={"session_token": token, "product": "sunflower"}).get_json()["update_ticket"]
        response = client.post("/api/python/update", json={
            "session_token": token, "product": "sunflower",
            "fragment_commitment": commitment, "update_ticket": ticket,
        })
        assert response.status_code == 200, response.get_json()
        reused = client.post("/api/python/update", json={
            "session_token": token, "product": "sunflower",
            "fragment_commitment": commitment, "update_ticket": ticket,
        })
        assert reused.status_code == 401
        envelope = response.get_json()["bundle"]
        salt = envelope["salt"]
        key_material = f"nexus-dual-v1|{hashlib.sha256(license_key.encode()).hexdigest()}|{commitment}|{device_id}|{salt}".encode()
        cipher = AES.new(hashlib.sha256(key_material).digest(), AES.MODE_GCM, nonce=base64.b64decode(envelope["nonce"]))
        opened = json.loads(cipher.decrypt_and_verify(base64.b64decode(envelope["ciphertext"]), base64.b64decode(envelope["tag"])).decode())
        assert opened["source"] == source
        assert opened["product"] == "sunflower"
