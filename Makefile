-include common.mk

update-common:
	wget -O common.mk https://raw.githubusercontent.com/ordinaryexperts/aws-marketplace-utilities/1.10.0/common.mk

REBRAND_SCRIPT_VERSION = 1.10.0
REBRAND_SCRIPT_URL = https://raw.githubusercontent.com/ordinaryexperts/aws-marketplace-utilities/$(REBRAND_SCRIPT_VERSION)/scripts

fetch-reprice-script:
	mkdir -p scripts
	wget -q -O scripts/marketplace_reprice.py     $(REBRAND_SCRIPT_URL)/marketplace_reprice.py
	wget -q -O scripts/marketplace_reprice_lib.py $(REBRAND_SCRIPT_URL)/marketplace_reprice_lib.py

marketplace-reprice-dry-run: build fetch-reprice-script
	docker compose run -w /code --rm devenv \
	  bash -c "PYTHONPATH=/code/scripts python3 /code/scripts/marketplace_reprice.py --dry-run"

marketplace-reprice: build fetch-reprice-script
	docker compose run -w /code --rm devenv \
	  bash -c "PYTHONPATH=/code/scripts python3 /code/scripts/marketplace_reprice.py"

deploy: build
	docker compose run -w /code/cdk --rm devenv cdk deploy \
	--require-approval never \
	--parameters AlbCertificateArn=arn:aws:acm:us-east-1:992593896645:certificate/943928d7-bfce-469c-b1bf-11561024580e \
	--parameters AlbIngressCidr=0.0.0.0/0 \
	--parameters AsgAmiIdv330=ami-07f5b5b63040185a7 \
	--parameters AsgDesiredCapacity=1 \
	--parameters AsgKeyName=oe-patterns-dev-dylan-us-east-1 \
	--parameters AsgMaxSize=2 \
	--parameters AsgMinSize=1 \
	--parameters AsgReprovisionString=$(shell date +%Y%m%d.%H%M%S) \
	--parameters CustomWpConfigParameterArn=arn:aws:ssm:us-east-1:992593896645:parameter/oe-patterns-wordpress-dylan-custom-wp-config \
	--parameters DnsHostname=wordpress-${USER}.dev.patterns.ordinaryexperts.com \
	--parameters DnsRoute53HostedZoneName=dev.patterns.ordinaryexperts.com \
	--parameters EnableSftp="true" \
	--parameters SesCreateDomainIdentity="false" \
	--parameters SftpIngressCidr=0.0.0.0/0

test-unit: build
	docker compose run -w /code/cdk --rm devenv python3 -m pytest -v tests/unit

# Run the playwright smoke test against the deployed dev stack.
# Override BASE_URL=... to test a different stack. Export WP_ADMIN_PASS (the
# "password" key of the stack's WordPress secret) without printing it.
test-integration: build
	docker compose run -w /code/test/integration --rm \
		-e BASE_URL=https://wordpress-${USER}.dev.patterns.ordinaryexperts.com \
		-e WP_ADMIN_PASS \
		devenv pytest test_install_and_post.py -v -s
