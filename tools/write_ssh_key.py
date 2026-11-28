"""Write an OpenSSH private key from an environment variable, repairing common paste damage
(missing BEGIN/END lines, CRLF, squashed newlines). Usage: write_ssh_key.py ENV_VAR PATH"""
import os, re, sys
var, path = sys.argv[1], os.path.expanduser(sys.argv[2])
raw = os.environ.get(var, "").replace("\r", "").strip()
lines = raw.split("\n")
print(f"{var}: {len(raw)} chars, {len(lines)} line(s); BEGIN marker: {raw.startswith('-----BEGIN OPENSSH PRIVATE KEY-----')}; "
      f"END marker: {raw.endswith('-----END OPENSSH PRIVATE KEY-----')}; looks like a PUBLIC key: {raw.startswith('ssh-')}")
m = re.search(r"-----BEGIN OPENSSH PRIVATE KEY-----(.*?)-----END OPENSSH PRIVATE KEY-----", raw, re.S)
body = "".join(m.group(1).split()) if m else ""
if not m and "".join(raw.split()).startswith("b3BlbnNzaC1rZXktdjE"):
    print("no BEGIN/END lines; adding them back")
    body = "".join(raw.split())
if body:
    raw = "-----BEGIN OPENSSH PRIVATE KEY-----\n" + "\n".join(body[i:i + 70] for i in range(0, len(body), 70)) + "\n-----END OPENSSH PRIVATE KEY-----"
os.makedirs(os.path.dirname(path), exist_ok=True)
with open(path, "w") as f:
    f.write(raw + "\n")
os.chmod(path, 0o600)
