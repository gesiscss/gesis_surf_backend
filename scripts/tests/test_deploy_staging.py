"""Exercise the staging deploy script without network or Docker access."""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "deploy-staging.sh"
SHA = "a" * 40


class DeploymentTests(unittest.TestCase):
    """Run the deployment script with isolated fake system commands."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.checkout = root / "checkout"
        self.checkout.mkdir()
        (self.checkout / ".git").mkdir()
        (self.checkout / ".env").touch()
        self.bin = root / "bin"
        self.bin.mkdir()
        self.log = root / "calls"

        self.write_command(
            "git",
            r"""
echo "git $*" >> "$CALLS"
case "$1" in
  branch) echo main ;;
  status) [ "${DIRTY:-0}" = 0 ] || echo ' M changed' ;;
  rev-parse) echo "$TARGET" ;;
  merge-base|merge) exit 0 ;;
  diff) [ "${BAD_INFRA_FILES:-0}" = 0 ] ;;
  show) echo candidate ;;
  ls-remote) printf '%s\trefs/heads/main\n' "${LATEST:-$TARGET}" ;;
  *) exit 1 ;;
esac
""",
        )
        self.write_command(
            "docker",
            r"""
echo "docker $*" >> "$CALLS"
if [ "$1" = inspect ]; then
  case "$3" in
    *com.docker.compose.project*) echo "$DEPLOY_PROJECT" ;;
    *postgresql/data*) echo actual_db ;;
    *elasticsearch/data*) echo actual_es ;;
    *Image*) echo sha256:oldimage ;;
    *) exit 1 ;;
  esac
elif [ "$1" = exec ]; then
  case "$*" in
    *socket.create_connection*)
      for port; do :; done
      if [ "$port" = 5555 ]; then
        [ "${BAD_FLOWER:-0}" = 0 ]
      else
        [ "${BAD_SOCKET:-0}" = 0 ]
      fi ;;
    *default_nodename*) echo celery@dedicated ;;
    *"inspect ping"*)
      case "$*" in
        *"--destination celery@dedicated"*) ;;
        *) exit 1 ;;
      esac
      [ "${BAD_CELERY:-0}" = 0 ] || exit 1
      if [ "${WRONG_WORKER:-0}" = 1 ]; then
        echo '{"celery@other":{"ok":"pong"}}'
      else
        echo '{"celery@dedicated":{"ok":"pong"}}'
      fi ;;
    *) exit 1 ;;
  esac
elif [ "$1" = compose ]; then
  case " $* " in
    *" config --format json "*)
      candidate=0
      case " $* " in *" -f - "*) candidate=1 ;; esac
      exec /usr/bin/python3 -c '
import json, os, sys
candidate = sys.argv[1] == "1"
config = {
    "services": {
        "db": {"volumes": [{"target": "/var/lib/postgresql/data",
                           "type": "volume", "source": "postgres-data"}]},
        "elasticsearch": {"volumes": [{"target": "/usr/share/elasticsearch/data",
                                      "type": "volume", "source": "elasticsearch_data"}]},
        "proxy": {"environment": {"DOMAIN": "rehearsal.example"}},
        "flower": {"ports": [{"target": 5555, "published": "5555",
                             "host_ip": "127.0.0.1"}]},
    },
    "volumes": {"postgres-data": {"name": "actual_db", "external": True},
                "elasticsearch_data": {"name": "actual_es"}},
}
if candidate:
    config["volumes"]["postgres-data"]["name"] = os.environ.get("CONFIG_DB", "actual_db")
    if os.environ.get("BAD_INFRA") == "1":
        config["services"]["db"]["image"] = "changed"
    if os.environ.get("EXPOSED_FLOWER") == "1":
        config["services"]["flower"]["ports"][0]["host_ip"] = "0.0.0.0"
print(json.dumps(config))
' "$candidate"
      ;;
    *" ps --all -q "*)
      for service; do :; done
      printf '%s_%s\n' "$DEPLOY_PROJECT" "$service" ;;
    *) exit 0 ;;
  esac
else
  exit 1
fi
""",
        )
        self.write_command("flock", "exit 0")
        self.write_command("sleep", "exit 0")
        self.write_command(
            "python3",
            r"""
case "$2" in
  *urllib.request*)
    echo "http-probe $3" >> "$CALLS"
    [ "${BAD_HTTP:-0}" = 0 ] ;;
  *) exec /usr/bin/python3 "$@" ;;
esac
""",
        )
        self.env = dict(
            os.environ,
            PATH=f"{self.bin}:{os.environ['PATH']}",
            CALLS=str(self.log),
            TARGET=SHA,
            DEPLOY_PROJECT="rehearsal_stack",
        )

    def write_command(self, name, body):
        """Create a command stub in the test-only PATH."""
        path = self.bin / name
        path.write_text("#!/bin/sh\n" + body, encoding="utf-8")
        path.chmod(0o755)

    def run_deploy(self, base_url="https://rehearsal.example", **variables):
        """Execute the script and return its result and command log."""
        result = subprocess.run(
            [
                "bash",
                str(SCRIPT),
                SHA,
                str(self.checkout),
                base_url,
                self.env["DEPLOY_PROJECT"],
            ],
            capture_output=True,
            text=True,
            env=dict(self.env, **variables),
            check=False,
        )
        calls = self.log.read_text(encoding="utf-8") if self.log.exists() else ""
        return result, calls

    def test_success_uses_sequential_services_and_checks_readiness(self):
        """Build and start services in order before reporting success."""
        result, calls = self.run_deploy()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(" build app celery_worker_1 flower proxy", calls)
        self.assertLess(calls.index(" stop app "), calls.index(" up -d --no-deps app"))
        self.assertLess(
            calls.index(" up -d --no-deps app"),
            calls.index(" up -d --no-deps celery_worker_1"),
        )
        self.assertLess(
            calls.index(" up -d --no-deps --force-recreate proxy"),
            calls.index(" up -d --no-deps celery_worker_1"),
        )
        self.assertLess(
            calls.index(" up -d --no-deps celery_worker_1"),
            calls.index(" up -d --no-deps flower"),
        )
        self.assertIn("inspect ping", calls)
        self.assertIn("http-probe https://rehearsal.example", calls)
        self.assertNotIn("staging.surfcollect.gesis.org", calls)
        self.assertNotIn("_GESIS", calls)
        self.assertIn("rehearsal_stack_flower python", calls)
        self.assertNotIn(" down", calls)

    def test_dirty_checkout_stops_before_docker_or_merge(self):
        """Leave the checkout and services untouched when the tree is dirty."""
        result, calls = self.run_deploy(DIRTY="1")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("checkout contains local changes", result.stderr)
        self.assertNotIn("docker ", calls)
        self.assertNotIn("git merge ", calls)

    def test_volume_mismatch_stops_before_build_and_shutdown(self):
        """Refuse to rebuild or stop services when the live volume differs."""
        result, calls = self.run_deploy(CONFIG_DB="wrong_db")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("configured volume does not match", result.stderr)
        self.assertNotIn(" build ", calls)
        self.assertNotIn(" stop ", calls)
        self.assertNotIn("git merge ", calls)

    def test_infrastructure_changes_stop_before_merge(self):
        """Reject unmanaged configuration or files instead of ignoring them."""
        for variables in ({"BAD_INFRA": "1"}, {"BAD_INFRA_FILES": "1"}):
            with self.subTest(variables=variables):
                result, calls = self.run_deploy(**variables)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("separate rollout is required", result.stderr)
                self.assertNotIn("git merge ", calls)
                self.assertNotIn(" build ", calls)
                self.assertNotIn(" stop ", calls)

    def test_deployment_url_must_match_selected_stack(self):
        """Reject URLs that could probe a different deployment."""
        for url in (
            "https://staging.surfcollect.gesis.org",
            "http://rehearsal.example",
            "https://rehearsal.example/other",
            "https://user:password@rehearsal.example",
        ):
            with self.subTest(url=url):
                result, calls = self.run_deploy(base_url=url)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("HTTPS origin matching proxy DOMAIN", result.stderr)
                self.assertNotIn("git merge ", calls)
                self.assertNotIn(" stop ", calls)

    def test_flower_must_be_loopback_only(self):
        """Reject publishing Flower on all interfaces before deployment."""
        result, calls = self.run_deploy(EXPOSED_FLOWER="1")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Flower port must be published on loopback only", result.stderr)
        self.assertNotIn("git merge ", calls)

    def test_stale_commit_stops_before_shutdown(self):
        """Do not restart services if main moved during the build."""
        result, calls = self.run_deploy(LATEST="b" * 40)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("main changed during the build", result.stderr)
        self.assertNotIn(" stop ", calls)

    def test_unready_api_stops_before_starting_workers(self):
        """Do not start other services while the API is unready."""
        result, calls = self.run_deploy(BAD_SOCKET="1")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(
            "rehearsal_stack_app did not become ready on port 9000", result.stderr
        )
        self.assertNotIn(" up -d --no-deps celery_worker_1", calls)
        self.assertNotIn(" up -d --no-deps --force-recreate proxy", calls)

    def test_flower_listener_failure_is_not_reported_as_success(self):
        """Require Flower even if its container still runs uWSGI."""
        result, calls = self.run_deploy(BAD_FLOWER="1")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("did not become ready on port 5555", result.stderr)
        self.assertNotIn("http-probe", calls)

    def test_celery_failure_is_not_reported_as_success(self):
        """Report failure if no Celery worker responds."""
        result, calls = self.run_deploy(BAD_CELERY="1")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("dedicated Celery worker did not answer", result.stderr)
        self.assertIn(" up -d --no-deps --force-recreate proxy", calls)

    def test_other_worker_reply_does_not_satisfy_readiness(self):
        """Reject another worker replying while the dedicated worker is absent."""
        result, calls = self.run_deploy(WRONG_WORKER="1")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("dedicated Celery worker did not answer", result.stderr)
        self.assertIn("--destination celery@dedicated", calls)
        self.assertNotIn("http-probe", calls)

    def test_http_failure_is_not_reported_as_success(self):
        """Report failure if the public API does not respond as expected."""
        result, calls = self.run_deploy(BAD_HTTP="1")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("did not return the expected", result.stderr)
        self.assertIn(" up -d --no-deps --force-recreate proxy", calls)


if __name__ == "__main__":
    unittest.main()
