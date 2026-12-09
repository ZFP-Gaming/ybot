"""Tests de integración para deploy/deploy-master.sh con harness aislado.

Git real (dos commits, origin bare, repo.git en el estado), app con .env
dummy, y stubs de flock/sleep/docker. El stub de docker simula imágenes:
build crea una imagen nueva (sana o rota según DOCKER_BUILD_CONNECTS) y
mueve el tag de Compose; up levanta la imagen apuntada por ese tag;
`image tag src dst` copia la identidad; logs responde según la imagen
activa. Así el rollback solo se confirma si el script retaguea de vuelta
la imagen anterior sana.
"""

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "deploy" / "deploy-master.sh"
COMPOSE_YML = "services:\n  bot:\n    build: .\n"

DOCKER_STUB = '''#!/usr/bin/env python3
import json, os, sys
args = sys.argv[1:]
env = os.environ
state = json.load(open(env["DOCKER_STATE"]))
with open(env["DOCKER_CALL_LOG"], "a") as f:
    f.write("docker " + " ".join(args) + "\\n")
def save():
    json.dump(state, open(env["DOCKER_STATE"], "w"))
if args[:2] == ["compose", "ps"]:
    print(state["running"] or "")
elif args[:2] == ["compose", "build"]:
    img = "built-%d" % len(state["images"])
    state["images"][img] = env.get("DOCKER_BUILD_CONNECTS") == "1"
    state["tags"][state["compose_tag"]] = img
    save()
    sys.exit(int(env.get("DOCKER_BUILD_RC", "0")))
elif args[:2] == ["compose", "up"]:
    if state["tags"].get(state["compose_tag"]) is None:
        sys.exit(1)
    state["running"] = "up-cid"
    state["active"] = state["tags"][state["compose_tag"]]
    save()
elif args[:1] == ["inspect"]:
    fmt = args[args.index("--format") + 1]
    if "StartedAt" in fmt:
        print("2026-01-01T00:00:00Z")
    elif "Running" in fmt:
        print("true" if state["running"] == args[-1] else "false")
    elif fmt == "{{.Image}}":
        print(state["active"])
    else:
        print(state["compose_tag"])
elif args[:2] == ["image", "tag"]:
    src = args[2] if args[2] in state["images"] else state["tags"][args[2]]
    state["tags"][args[3]] = src
    save()
elif args[:1] == ["logs"]:
    print("Ybot conectado a Discord" if state["images"].get(state["active"])
          else "sin conexion")
'''

HEALTHY_STATE = {
    "compose_tag": "ybot-bot:latest",
    "tags": {"ybot-bot:latest": "prev-img"},
    "images": {"prev-img": True},
    "running": "prev-cid",
    "active": "prev-img",
}
BOOTSTRAP_STATE = {
    "compose_tag": "ybot-bot:latest", "tags": {}, "images": {},
    "running": None, "active": None,
}


class DeployTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="ybot-deploy-")
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.state, self.app, self.bin, self.home = (
            self.tmp / p for p in ("state", "app", "bin", "home"))
        for d in (self.state, self.app, self.bin, self.home):
            d.mkdir()
        (self.home / ".gitconfig").write_text("[safe]\n\tdirectory = *\n")
        self.calls = self.tmp / "docker-calls.log"
        self.docker_state = self.tmp / "docker-state.json"
        for name, body in (("flock", "exit 0\n"), ("sleep", "exit 0\n"),
                           ("docker", DOCKER_STUB)):
            p = self.bin / name
            p.write_text("#!/bin/bash\n" + body if name != "docker" else body)
            p.chmod(0o755)
        self._setup_repo()
        code = SCRIPT.read_text()
        self.assertIn("state=/var/lib/ybot-deploy", code)
        self.assertIn("app=/opt/ybot", code)
        self.script = self.tmp / "deploy-under-test.sh"
        self.script.write_text(
            code.replace("state=/var/lib/ybot-deploy", "state='%s'" % self.state)
                .replace("app=/opt/ybot", "app='%s'" % self.app))
        self.script.chmod(0o755)

    def git(self, *args, cwd=None):
        env = dict(os.environ, HOME=str(self.home), GIT_CONFIG_NOSYSTEM="1")
        return subprocess.run(["git", *args], cwd=cwd, env=env,
                              capture_output=True, text=True,
                              check=True).stdout.strip()

    def _setup_repo(self):
        src = self.tmp / "src"
        src.mkdir()
        self.git("init", "-b", "master", str(src))
        self.git("config", "user.email", "t@t", cwd=src)
        self.git("config", "user.name", "t", cwd=src)
        (src / "docker-compose.yml").write_text(COMPOSE_YML)
        for msg, sha_attr in (("baseline", "baseline"), ("candidato", "candidate")):
            (src / "bot.py").write_text(msg + "\n")
            self.git("add", "-A", cwd=src)
            self.git("commit", "-m", msg, cwd=src)
            setattr(self, sha_attr, self.git("rev-parse", "HEAD", cwd=src))
        origin = self.tmp / "origin.git"
        self.git("clone", "--bare", str(src), str(origin))
        repo = self.state / "repo.git"
        self.git("init", "--bare", str(repo))
        self.git("--git-dir", str(repo), "config", "core.bare", "false")
        self.git("--git-dir", str(repo), "remote", "add", "origin", str(origin))
        self.git("--git-dir", str(repo), "fetch", "-q", "--no-tags", "origin",
                 "+refs/heads/master:refs/remotes/origin/master")
        self.git("--git-dir", str(repo), "--work-tree", str(self.app),
                 "checkout", "-q", "--detach", "--force", self.baseline)
        (self.app / ".env").write_text("TOKEN=dummy\n")

    def run_deploy(self, sha, bootstrap=False, **extra):
        if bootstrap:
            self.docker_state.write_text(json.dumps(BOOTSTRAP_STATE))
        else:
            self.docker_state.write_text(json.dumps(HEALTHY_STATE))
            (self.state / "deployed-sha").write_text(self.baseline + "\n")
        env = dict(
            os.environ, HOME=str(self.home), GIT_CONFIG_NOSYSTEM="1",
            PATH=str(self.bin) + os.pathsep + os.environ["PATH"],
            SSH_ORIGINAL_COMMAND="deploy " + sha,
            DOCKER_STATE=str(self.docker_state),
            DOCKER_CALL_LOG=str(self.calls), **extra)
        return subprocess.run(["bash", str(self.script)], env=env,
                               cwd=self.tmp, capture_output=True, text=True)

    def docker_calls(self):
        return self.calls.read_text().splitlines() if self.calls.exists() else []

    def marker(self):
        p = self.state / "deployed-sha"
        return p.read_text().strip() if p.exists() else None

    def head(self):
        return self.git("--git-dir", str(self.state / "repo.git"),
                        "rev-parse", "HEAD")

    def test_deploy_valido_exitoso_actualiza_marcador(self):
        r = self.run_deploy(self.candidate, DOCKER_BUILD_CONNECTS="1")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.marker(), self.candidate)
        self.assertEqual(self.head(), self.candidate)
        self.assertIn("Desplegado y conectado a Discord", r.stdout)

    def test_build_fallido_no_hace_up_ni_toca_marcador(self):
        r = self.run_deploy(self.candidate, DOCKER_BUILD_RC="1")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(self.marker(), self.baseline)
        self.assertEqual(self.head(), self.baseline)
        calls = self.docker_calls()
        self.assertEqual(len([c for c in calls if "compose build" in c]), 1)
        self.assertFalse([c for c in calls if "compose up" in c])

    def test_fallo_de_conexion_recupera_anterior_y_termina_no_cero(self):
        r = self.run_deploy(self.candidate)  # candidato construido roto
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(self.marker(), self.baseline)
        self.assertEqual(self.head(), self.baseline)
        self.assertIn("Rollback conectado a Discord: %s" % self.baseline,
                      r.stderr)
        calls = self.docker_calls()
        # Sin retag de recuperación el tag de Compose seguiría apuntando a la
        # imagen rota y el mensaje anterior no aparecería.
        self.assertEqual(len([c for c in calls if "compose build" in c]), 1)
        self.assertEqual(len([c for c in calls if c.startswith("docker image tag")]), 2)
        ups = [c for c in calls if "compose up" in c]
        self.assertEqual(len(ups), 2)
        self.assertIn("--no-build --no-deps --pull never bot", ups[1])
        # Se re-chequeó la conexión (imagen anterior sana) tras el up de rollback.
        self.assertTrue(any(c.startswith("docker logs")
                            for c in calls[calls.index(ups[1]) + 1:]))

    def test_primer_deploy_sin_historial_no_reporta_rollback_exitoso(self):
        r = self.run_deploy(self.candidate, bootstrap=True)
        self.assertNotEqual(r.returncode, 0)
        self.assertIsNone(self.marker())
        self.assertNotIn("Rollback conectado a Discord", r.stderr)
        self.assertNotIn("Desplegado y conectado a Discord", r.stdout)
        calls = self.docker_calls()
        # Ni segundo up ni intento de retag sin imagen previa capturada.
        self.assertEqual(len([c for c in calls if "compose up" in c]), 1)
        self.assertFalse([c for c in calls if c.startswith("docker image tag")])


if __name__ == "__main__":
    unittest.main()
