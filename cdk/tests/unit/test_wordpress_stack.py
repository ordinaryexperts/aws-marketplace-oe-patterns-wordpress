import json
import os
import re

import aws_cdk as core
import aws_cdk.assertions as assertions

from wordpress.wordpress_stack import WordPressStack


def synth():
    app = core.App()
    stack = WordPressStack(app, "wordpress")
    return assertions.Template.from_stack(stack)


def _user_data_sub(t):
    lts = t.find_resources("AWS::EC2::LaunchTemplate")
    assert len(lts) == 1
    user_data = next(iter(lts.values()))["Properties"]["LaunchTemplateData"]["UserData"]
    # UserData is Fn::Base64 of Fn::Sub [template, variables]
    sub = user_data["Fn::Base64"]["Fn::Sub"]
    return sub[0], sub[1]


def _alb_target_group(t):
    tg = t.find_resources("AWS::ElasticLoadBalancingV2::TargetGroup")["AlbTargetGroup"]
    return tg["Properties"]


def test_alb_health_check_uses_elb_check_and_requires_200():
    props = _alb_target_group(synth())
    assert props["HealthCheckPath"] == "/elb-check"
    assert props["Matcher"] == {"HttpCode": "200"}
    assert props["Protocol"] == "HTTPS"
    assert props["Port"] == 443


PACKER_SCRIPT = os.path.join(os.path.dirname(__file__), "..", "..", "..", "packer", "debian_13_appinstall.sh")


def test_ami_serves_elb_check_outside_wordpress_docroot():
    with open(PACKER_SCRIPT) as f:
        script = f.read()
    assert "Alias /elb-check /var/www/elb-check/elb-check.php" in script
    assert "a2enconf elb-check" in script
    # the .php file must not be served as a static 200 when PHP isn't loaded
    assert re.search(r"<IfModule !php_module>\s*Require all denied\s*</IfModule>", script)
    # wp-config.php is read with ABSPATH pointing at an empty stub, so WordPress
    # (and its installer redirect) is never loaded by the health check
    assert "define('ABSPATH', __DIR__ . '/stub/');" in script
    assert ": > /var/www/elb-check/stub/wp-settings.php" in script
    assert "real_connect(" in script
    assert "http_response_code(503);" in script
    # the endpoint exists before apache2 is enabled at boot
    assert script.index("a2enconf elb-check") < script.index("systemctl disable apache2")


def test_cfn_signal_waits_for_the_health_check():
    script, _ = _user_data_sub(synth())
    wait = "curl -skf -o /dev/null --max-time 5 --retry 60 --retry-delay 5 --retry-all-errors https://localhost/elb-check"
    assert wait in script
    start = script.index("systemctl start apache2")
    signal = script.index("cfn-signal --exit-code $?")
    assert start < script.index(wait) < signal
    # the signal's exit code is the chained start && health-check wait
    between = script[start:signal]
    assert re.search(r"systemctl start apache2 \\\n\s+&& curl -skf", between)


def test_user_data_sub_references_are_all_defined():
    # Fn::Sub would substitute a PHP/shell ${...} in the embedded scripts, and fail
    # on an unknown name. Every ${Name} must be a pseudo parameter, a template
    # parameter/resource, or a passed variable; ${!...} is an escaped literal.
    t = synth()
    script, variables = _user_data_sub(t)
    tmpl = t.to_json()
    known = set(variables) | set(tmpl.get("Parameters", {})) | set(tmpl["Resources"])
    for ref in re.findall(r"\$\{([^}]*)\}", script):
        if ref.startswith("!"):
            continue
        name = ref.split(".")[0]
        assert name.startswith("AWS::") or name in known, ref


# Longest values the user data substitutions can render to on a stack named with
# CloudFormation's 128-character maximum. Generated names embed the stack name:
# log groups are <stack>-<logical id>-<12 chars>, the secrets <stack>/<path>-<6 chars>.
STACK_NAME_MAX = 128
SECRET_ARN_PREFIX = "arn:aws:secretsmanager:ap-southeast-4:123456789012:secret:"
WORST_CASE_LENGTHS = {
    "AWS::StackName": STACK_NAME_MAX,
    "AWS::Region": len("ap-southeast-4"),
    "AsgAppLogGroup": STACK_NAME_MAX + len("-AsgAppLogGroup-") + 12,
    "AsgSystemLogGroup": STACK_NAME_MAX + len("-AsgSystemLogGroup-") + 12,
    "InstanceSecretName": STACK_NAME_MAX + len("/instance/credentials"),
    "SecretArn": len(SECRET_ARN_PREFIX) + STACK_NAME_MAX + len("/wordpress/secret-") + 6,
    "DbSecretArn": len(SECRET_ARN_PREFIX) + STACK_NAME_MAX + len("/db/secret-") + 6,
    # the generated cluster identifier is at most 63 characters
    "DbCluster.Endpoint.Address": 63 + len(".cluster-abcdefghijkl.ap-southeast-4.rds.amazonaws.com"),
    "DbCluster.Endpoint.Port": 5,
    "AppEfs": len("fs-0123456789abcdef0"),
    "CustomWpConfigParameterArn": 128,
    "DnsHostname": 128,
}
OTHER_SUBSTITUTION_LENGTH = 64


def test_user_data_fits_the_ec2_16_kib_limit_with_a_long_stack_name():
    # EC2 rejects user data over 16384 bytes (the launch template fails with
    # InvalidUserData.Malformed). Each ${...} renders in full, so a value that
    # embeds the stack name costs up to ~160 bytes per reference: reference
    # those once in user_data.sh and use shell variables.
    script, _ = _user_data_sub(synth())
    rendered = re.sub(
        r"\$\{([^}!]*)\}",
        lambda m: "x" * WORST_CASE_LENGTHS.get(m.group(1), OTHER_SUBSTITUTION_LENGTH),
        script,
    ).replace("${!", "${")
    assert len(rendered.encode()) <= 16384 - 512


def test_user_data_references_each_stack_named_value_once():
    script, _ = _user_data_sub(synth())
    for name in ("AsgAppLogGroup", "AsgSystemLogGroup", "SecretArn", "DbSecretArn",
                 "InstanceSecretName", "CustomWpConfigParameterArn", "DnsHostname"):
        # cdk-common's own prelude references each log group once as well
        limit = 2 if name.endswith("LogGroup") else 1
        assert script.count("${" + name + "}") <= limit, name


def test_self_signed_cert_cn_uses_the_truncated_hostname():
    # a single-quoted -subj would put the literal text $DNS_HOSTNAME_TRUNCATED in the CN
    script, _ = _user_data_sub(synth())
    assert re.search(r'DNS_HOSTNAME_TRUNCATED=\$\(echo "[^"]+" \| cut -c1-64\)', script)
    assert '-subj "/CN=$DNS_HOSTNAME_TRUNCATED"' in script
    assert "'/CN=$DNS_HOSTNAME_TRUNCATED'" not in script
