# Deploying on AWS Lightsail

**Nothing has been launched.** Do not create the instance until Kurian has confirmed the size and
the monthly cost through Nova. No payment method is added; his existing AWS account is used.

## Proposed size (awaiting approval)

> **Update, 2026-12-30:** upload-to-quote adds a virus scanner that needs about 3 GB of memory by itself. The proposal is now the **4 GB instance at US$24 a month**
> and a 100 GB bucket at US$3, plus snapshots: about US$30 to 31, before tax. The 2 GB figures below cover the widget backend alone. See [the design](../../docs/backend-design.md#14-deployment-impact).

| Item | Size | US$ a month |
| --- | --- | --- |
| Lightsail Linux instance, public IPv4 | 2 GB RAM, 2 vCPU, 60 GB SSD, 3 TB transfer | 12.00 |
| Postgres | on the same instance | 0.00 |
| Automatic snapshots | $0.05 per GB-month stored, 60 GB disk at most to start | up to about 3.00 to start; grows with changes |
| **Total** | | **about 12 to 15, before tax** |

Prices were checked on 2026-12-30 against AWS's bundle list and public guides, not in the
ca-central-1 console. Confirm them there first (read-only, free):

    aws lightsail get-bundles --region ca-central-1 \
      --query "bundles[?ramSizeInGb==\`2.0\`].[bundleId,price,publicIpv4AddressCount,isActive,supportedPlatforms]"

A Lightsail managed Postgres starts at US$15 a month more. It can wait until there are paying customers.
Not included: a domain, SMS or email sending, and a language model.

## Layout

One Ubuntu 24.04 instance in Montreal (ca-central-1), no Docker:

    internet -> nginx (TLS, rate limits) -> uvicorn (127.0.0.1:8000) -> Postgres (local socket)
                                            sqw-worker (CRM webhooks) -> Postgres

The API's database role owns nothing and cannot bypass row-level security.

## After approval

1. Create the instance in ca-central-1, attach a static IP, and open ports 80 and 443. Limit port 22 to Kurian's address.
2. On the instance: `git clone https://github.com/kuriangeorgebinu/solar-quote-widget && sudo ./solar-quote-widget/deploy/lightsail/setup.sh API_DOMAIN`
3. Point the domain at the static IP, then `sudo certbot --nginx -d API_DOMAIN`.
4. A person checks each rule file, then `sudo sqw approve-rule ON-2026.11.1 --by "NAME"` (and the others). Production shows
   booking only until this is done.
5. `sudo sqw create-tenant --name ... --timezone America/Toronto --contact-line ... --mailing-address ...`
6. Turn on automatic snapshots in the Lightsail console. The nightly dumps in `/var/backups/sqw` are on the same disk.

To update: rerun `setup.sh`. `setup.sh` has been syntax-checked but not yet run on a real instance.
