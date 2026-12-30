"""User data error handling: a failed setup step must signal CloudFormation
FAILURE instead of letting the instance signal success while broken."""
import re
import subprocess
from pathlib import Path

import pytest

UD = Path(__file__).resolve().parents[2] / 'wordpress/user_data.sh'


def _helpers():
    """The fail / need_keys definitions from the user data, Fn::Sub-rendered."""
    s = UD.read_text()
    start = s.index("# fail MSG:")
    end = s.index("\n}\n", s.index("need_keys() {")) + 3
    return (s[start:end]
            .replace("${AWS::StackName}", "teststack")
            .replace("${AWS::Region}", "us-east-1"))


def _run(tmp_path, body):
    log = tmp_path / "cfn-signal.log"
    stub = f'cfn-signal() {{ echo "$*" >> {log}; }}\n'
    r = subprocess.run(["bash", "-c", stub + _helpers() + body + "\necho REACHED END\n"],
                       capture_output=True, text=True)
    return r, (log.read_text() if log.exists() else "")


@pytest.mark.parametrize("content", ['{"a": "x", "b": "y"}', '{"a": "x", "b": 5, "c": null}'])
def test_need_keys_passes_when_every_key_has_a_value(tmp_path, content):
    f = tmp_path / "s.json"
    f.write_text(content)
    r, signals = _run(tmp_path, f"need_keys {f} a b")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "REACHED END" in r.stdout
    assert signals == ""


@pytest.mark.parametrize("content", [
    "",                          # the secret fetch failed: jq -r . wrote nothing
    '{"a": "x"}',                # key missing (check-secrets.py didn't add it)
    '{"a": "x", "b": null}',
    '{"a": "x", "b": ""}',
    "not json",
])
def test_need_keys_signals_failure_and_stops(tmp_path, content):
    f = tmp_path / "s.json"
    f.write_text(content)
    r, signals = _run(tmp_path, f"need_keys {f} a b")
    assert r.returncode == 1
    assert "REACHED END" not in r.stdout
    assert signals == "--exit-code 1 --stack teststack --resource Asg --region us-east-1\n"
    assert "ERROR:" in r.stdout


def test_fail_signals_failure_and_stops(tmp_path):
    r, signals = _run(tmp_path, 'false || fail "step failed"')
    assert r.returncode == 1
    assert "ERROR: step failed" in r.stdout
    assert "REACHED END" not in r.stdout
    assert signals.startswith("--exit-code 1 ")


def test_need_keys_does_not_print_secret_values(tmp_path):
    f = tmp_path / "s.json"
    f.write_text('{"a": "s3cr3t-value"}')
    r, _ = _run(tmp_path, f"need_keys {f} a b")
    assert "s3cr3t-value" not in r.stdout + r.stderr


def test_helpers_are_defined_before_first_use():
    s = UD.read_text()
    defined = s.index("need_keys() {")
    for m in re.finditer(r"^(?:.*\|\| )?(?:fail|need_keys) ", s, re.M):
        assert m.start() > defined, s[m.start():m.start() + 80]


GUARDS = [
    ('efs_must_be_mounted', '^mount -a\\n(.*\\n){0,4}mountpoint -q /mnt/efs \\|\\| fail '),
    ('check_secrets_failure_fails_the_boot', '^/root/check-secrets\\.py .* \\|\\| fail '),
    ('instance_secret_is_validated', '^need_keys /opt/oe/patterns/instance\\.json access_key_id secret_access_key smtp_password$'),
    ('salts_are_validated', '^need_keys /opt/oe/patterns/wordpress/secret\\.json AUTH_KEY SECURE_AUTH_KEY LOGGED_IN_KEY NONCE_KEY \\\\\\n    AUTH_SALT SECURE_AUTH_SALT LOGGED_IN_SALT NONCE_SALT$'),
    ('db_secret_is_validated', '^need_keys /opt/oe/patterns/wordpress/db-secret\\.json username password$'),
    ('files_copy_failure_fails_the_boot', '^  cp -a /root/wordpress /mnt/efs \\|\\| fail '),
    ('custom_config_fetch_failure_fails_the_boot', 'CUSTOM_CONFIG_VALUE=\\$\\(aws ssm get-parameter .*\\) \\\\\\n        \\|\\| fail '),
]


@pytest.mark.parametrize("name,pattern", GUARDS, ids=[g[0] for g in GUARDS])
def test_setup_step_is_guarded(name, pattern):
    assert re.search(pattern, UD.read_text(), re.M), name
