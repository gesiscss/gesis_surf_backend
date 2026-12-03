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
    *com.docker.compose.project*) echo gesis_surf_backend ;;
    *postgresql/data*) echo actual_db ;;
    *elasticsearch/data*) echo actual_es ;;
    *Image*) echo sha256:oldimage ;;
    *) exit 1 ;;
  esac
elif [ "$1" = exec ]; then
  case "$*" in
    *socket.create_connection*) [ "${BAD_SOCKET:-0}" = 0 ] ;;
    *"inspect ping"*) [ "${BAD_CELERY:-0}" = 0 ] ;;
    *) exit 1 ;;
  esac
elif [ "$1" = compose ]; then
  case " $* " in
    *" config --format json "*)
      printf '%s%s%s%s%s%s' \
        '{"services":{"db":{"volumes":[{"target":"/var/lib/postgresql/data",' \
        '"type":"volume","source":"postgres-data"}]},"elasticsearch":{' \
        '"volumes":[{"target":"/usr/share/elasticsearch/data","type":"volume",' \
        '"source":"elasticsearch_data"}]}},"volumes":{"postgres-data":{"name":"' \
        "${CONFIG_DB:-actual_db}" \
        '","external":true},"elasticsearch_data":{"name":"actual_es"}}}'
      ;;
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
  *urllib.request*) [ "${BAD_HTTP:-0}" = 0 ] ;;
  *) exec /usr/bin/python3 "$@" ;;
esac
""",
        )
        self.env = dict(
            os.environ,
            PATH=f"{self.bin}:{os.environ['PATH']}",
            CALLS=str(self.log),
            TARGET=SHA,
        )

    def write_command(self, name, body):
        """Create a command stub in the test-only PATH."""
        path = self.bin / name
        path.write_text("#!/bin/sh\n" + body, encoding="utf-8")
        path.chmod(0o755)

    def run_deploy(self, **variables):
        """Execute the script and return its result and command log."""
        result = subprocess.run(
            ["bash", str(SCRIPT), SHA, str(self.checkout)],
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
        self.assertLess(calls.index(" stop app "), calls.index(" up -d --no-deps app"))
        self.assertLess(
            calls.index(" up -d --no-deps app"),
            calls.index(" up -d --no-deps celery_worker_1"),
        )
        self.assertLess(
            calls.index(" restart proxy"),
            calls.index(" up -d --no-deps celery_worker_1"),
        )
        self.assertLess(
            calls.index(" up -d --no-deps celery_worker_1"),
            calls.index(" up -d --no-deps flower"),
        )
        self.assertIn("inspect ping", calls)
        self.assertIn(" restart proxy", calls)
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
        self.assertIn("api_GESIS did not become ready", result.stderr)
        self.assertNotIn(" up -d --no-deps celery_worker_1", calls)
        self.assertNotIn(" restart proxy", calls)

    def test_celery_failure_is_not_reported_as_success(self):
        """Report failure if no Celery worker responds."""
        result, calls = self.run_deploy(BAD_CELERY="1")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("no Celery worker answered", result.stderr)
        self.assertIn(" restart proxy", calls)

    def test_http_failure_is_not_reported_as_success(self):
        """Report failure if the public API does not respond as expected."""
        result, calls = self.run_deploy(BAD_HTTP="1")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("did not return the expected", result.stderr)
        self.assertIn(" restart proxy", calls)


if __name__ == "__main__":
    unittest.main()
