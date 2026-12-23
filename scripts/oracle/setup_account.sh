#!/usr/bin/env bash
# Non-interactive helper after an Oracle Cloud account exists.
# Prints the remaining setup steps and, when OCI CLI is configured, lists
# availability domains, subnets, and Ubuntu 24.04 aarch64 images.
set -euo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

cat <<'EOF'
Oracle Cloud A1 setup (no secrets are written by this script)

1. Sign up at https://www.oracle.com/cloud/free/
   Home region cannot be changed later. Prefer:
     ap-singapore-1  Singapore
     ap-tokyo-1      Tokyo
     ap-seoul-1      Seoul
     ap-mumbai-1     Mumbai
   Always Free compute must live in the home region.
   Do not pick South Korea North (Chuncheon): Always Free A1 is not offered there.

2. Enable MFA: Console -> Profile -> User settings -> Multi-factor authentication.

3. Create a VCN with a public subnet (Networking -> Virtual cloud networks ->
   Start VCN Wizard -> Create VCN with Internet Connectivity). Note the subnet OCID.

4. Install OCI CLI:
     pipx install oci-cli
     # or: pip install --user oci-cli
   Then: oci setup config
   Keep ~/.oci/config and the API private key outside this repo. chmod 600 them.

5. Copy scripts/oracle/env.example to a file OUTSIDE git, fill OCIDs, then:
     set -a; source /path/to/oracle.env; set +a

6. List Ubuntu 24.04 ARM images (plain aarch64, not Minimal):
     oci compute image list \
       --compartment-id "$COMPARTMENT_OCID" \
       --operating-system "Canonical Ubuntu" \
       --operating-system-version "24.04" \
       --shape VM.Standard.A1.Flex \
       --query 'data[].{name:"display-name", id:id}' \
       --output table

7. Run the claimer in tmux/screen/systemd (see scripts/oracle/README.md).

EOF

if ! command -v oci >/dev/null 2>&1; then
  echo "OCI CLI not on PATH yet. Install it, run 'oci setup config', then re-run this script."
  exit 0
fi

if [[ ! -f "${HOME}/.oci/config" ]]; then
  echo "OCI CLI found, but ~/.oci/config is missing. Run: oci setup config"
  exit 0
fi

COMPARTMENT_OCID="${COMPARTMENT_OCID:-}"
if [[ -z "$COMPARTMENT_OCID" ]]; then
  COMPARTMENT_OCID="$(awk -F= '/^tenancy=/{print $2; exit}' "${HOME}/.oci/config" | tr -d '[:space:]')"
  echo "COMPARTMENT_OCID not set; using tenancy OCID from ~/.oci/config as compartment."
fi

echo
echo "== Availability domains =="
oci iam availability-domain list --compartment-id "$COMPARTMENT_OCID" \
  --query 'data[].name' --output table || true

echo
echo "== Subnets =="
oci network subnet list --compartment-id "$COMPARTMENT_OCID" \
  --query 'data[].{name:"display-name", id:id, public:"prohibit-public-ip-on-vnic"}' \
  --output table || true

echo
echo "== Ubuntu 24.04 images for VM.Standard.A1.Flex =="
oci compute image list \
  --compartment-id "$COMPARTMENT_OCID" \
  --operating-system "Canonical Ubuntu" \
  --operating-system-version "24.04" \
  --shape VM.Standard.A1.Flex \
  --query 'data[].{name:"display-name", id:id}' \
  --output table || true

echo
echo "Pick the image whose display name contains Canonical-Ubuntu-24.04-aarch64"
echo "and does not contain Minimal. Put that OCID in IMAGE_OCID."
echo "Sample env: $DIR/env.example"
