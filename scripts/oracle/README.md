# Oracle Cloud Always Free ARM (A1) — giành slot cho Cloud Phone

Bộ script này **không** đăng ký hộ tài khoản. Chủ máy tự tạo Oracle Cloud Free Tier, rồi chạy claimer khi region báo `Out of host capacity`.

Không dùng automation chuột/bàn phím. Không commit API key, `~/.oci`, file env thật, hay Telegram token.

## Chọn home region khi đăng ký

Home region **không đổi được** sau khi tạo tenancy. Always Free compute chỉ tạo được trong home region.

Ưu tiên một trong các region sau (gần Việt Nam, thường có A1):

| Console name | Region identifier |
|---|---|
| Singapore | `ap-singapore-1` |
| Tokyo | `ap-tokyo-1` |
| Seoul | `ap-seoul-1` |
| Mumbai | `ap-mumbai-1` |

Không chọn **South Korea North (Chuncheon)**: Oracle không cho tạo Always Free A1 ở đó.

Đăng ký: [https://www.oracle.com/cloud/free/](https://www.oracle.com/cloud/free/). Thẻ ngân hàng dùng để xác minh; tài nguyên Always Free không bị trừ nếu không vượt hạn mức.

Bật MFA ngay: Console → Profile → User settings → Multi-factor authentication.

## Quota Always Free (đối chiếu Console trước khi chạy)

Tài liệu Always Free của Oracle (2026) ghi Ampere A1 như sau:

- Shape: `VM.Standard.A1.Flex`
- **1,500 OCPU-hours + 9,000 GB-hours / tháng**, tương đương **2 OCPU và 12 GB RAM** với tenancy Always Free
- Block volume (boot + block): **200 GB** tổng, home region
- Boot volume tối thiểu khoảng 47–50 GB

Nhiều hướng dẫn cũ ghi **4 OCPU / 24 GB**. Script mặc định `OCPU=4` `RAM_GB=24` `BOOT_VOLUME_GB=200` theo yêu cầu Cloud Phone. Nếu Console → Governance → Limits, Quotas and Usage chỉ còn 2/12, hoặc launch trả `LimitExceeded`, hạ xuống:

```bash
OCPU=2
RAM_GB=12
```

Một số tài khoản PAYG vẫn được hỗ trợ miệng là giữ 4/24 miễn phí; Oracle chưa ghi rõ trên trang Always Free. Đừng giả định 4/24 sẽ thành công.

Nguồn: [Always Free Resources](https://docs.oracle.com/en-us/iaas/Content/FreeTier/freetier_topic-Always_Free_Resources.htm)

## Cảnh báo idle reclaim

Oracle **có thể thu hồi** instance Always Free nếu trong 7 ngày liên tục cả ba điều sau đúng:

- CPU 95th percentile < 20%
- Network < 20%
- Memory < 20% (chỉ A1)

Cloud Phone chạy Redroid thường giữ CPU/RAM trên ngưỡng đó. Vẫn sao lưu dữ liệu quan trọng ra ngoài boot volume.

## Cài OCI CLI và API key

Trên máy Linux/WSL sẽ chạy claimer:

```bash
pipx install oci-cli
# hoặc: pip install --user oci-cli
oci setup config
```

`oci setup config` tạo `~/.oci/config` và cặp API key. Để file đó **ngoài repo**, `chmod 600`.

Tạo SSH key nếu chưa có:

```bash
ssh-keygen -t ed25519 -f ~/.ssh/cloud-phone-a1 -N ""
```

## VCN / subnet

Console → Networking → Virtual cloud networks → **Start VCN Wizard** → Create VCN with Internet Connectivity.

Ghi lại OCID của **public subnet**. Security list mặc định của wizard đã mở SSH 22; Cloud Phone sau này sẽ cần thêm cổng gateway/web — mở khi triển khai, không mở sẵn toàn bộ.

Compartment: có thể dùng root (tenancy OCID, dòng `tenancy=` trong `~/.oci/config`).

## Lấy IMAGE_OCID Ubuntu 24.04 aarch64

Dùng image **Canonical Ubuntu 24.04 aarch64** thường, không dùng Minimal (Oracle ghi Minimal không hỗ trợ Arm).

```bash
oci compute image list \
  --compartment-id "$COMPARTMENT_OCID" \
  --operating-system "Canonical Ubuntu" \
  --operating-system-version "24.04" \
  --shape VM.Standard.A1.Flex \
  --query 'data[].{name:"display-name", id:id}' \
  --output table
```

Chọn dòng `Canonical-Ubuntu-24.04-aarch64-...` mới nhất, không chứa `Minimal`. Image OCID khác nhau theo region.

Hoặc chạy helper (không ghi secret):

```bash
bash scripts/oracle/setup_account.sh
```

## File env

```bash
mkdir -p ~/.config/cloud-phone
cp scripts/oracle/env.example ~/.config/cloud-phone/oracle.env
chmod 600 ~/.config/cloud-phone/oracle.env
# sửa OCID, đường dẫn SSH public key, IMAGE_OCID
```

Biến bắt buộc: `COMPARTMENT_OCID`, `SUBNET_OCID`, `SSH_PUBLIC_KEY_PATH`, `IMAGE_OCID`.

`AVAILABILITY_DOMAINS` để trống thì script tự gọi `oci iam availability-domain list`.

Telegram (tuỳ chọn): `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`. Để trống thì bỏ qua.

## Chạy claimer

Vòng lặp vô hạn (`MAX_ATTEMPTS=0`), mỗi lần thử AD kế tiếp, nghỉ `SLEEP_SECS` (mặc định 60) cộng jitter. `Out of host capacity` và lỗi limit/rate thì log rồi thử tiếp. Thành công thì in `INSTANCE_OCID` + `PUBLIC_IP`, gửi Telegram nếu có, rồi dừng. Ctrl+C dừng sạch.

```bash
# tmux
tmux new -s oracle-claim
set -a; source ~/.config/cloud-phone/oracle.env; set +a
bash scripts/oracle/claim_arm.sh --env-file ~/.config/cloud-phone/oracle.env

# screen
screen -S oracle-claim
bash scripts/oracle/claim_arm.sh --env-file ~/.config/cloud-phone/oracle.env
```

systemd user service (ví dụ):

```ini
[Unit]
Description=Claim Oracle A1 for Cloud Phone
After=network-online.target

[Service]
Type=simple
EnvironmentFile=%h/.config/cloud-phone/oracle.env
ExecStart=/usr/bin/python3 %h/cloud-phone/scripts/oracle/claim_arm.py --env-file %h/.config/cloud-phone/oracle.env
Restart=on-failure
RestartSec=30

[Install]
WantedBy=default.target
```

Sửa đường dẫn cho đúng máy. Không đặt unit này nếu chưa có env file.

Log mặc định ra stdout. Đặt `LOG_FILE` để xoay file (mặc định 1 MiB × 3 bản).

## SSH vào instance

Ubuntu image dùng user `ubuntu`:

```bash
ssh -i ~/.ssh/cloud-phone-a1 ubuntu@PUBLIC_IP
```

Nếu timeout: kiểm tra instance RUNNING, public IP, security list TCP 22, và đúng private key.

## Kiểm thử (không cần OCI CLI)

```bash
python -m pytest tests/oracle -q
```

## Không commit

- `~/.oci/` và mọi `*.pem`
- `oracle.env` / `.env`
- Telegram bot token
- private SSH key
