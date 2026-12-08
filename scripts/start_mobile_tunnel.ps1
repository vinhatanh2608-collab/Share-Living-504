$ErrorActionPreference = "Stop"
try {
    $site = Invoke-WebRequest http://127.0.0.1:1420 -UseBasicParsing -TimeoutSec 3
    if ($site.StatusCode -ne 200) { throw "Frontend chưa sẵn sàng." }
    $health = Invoke-WebRequest http://127.0.0.1:1420/health/live -UseBasicParsing -TimeoutSec 4
    if ($health.Headers["Content-Type"] -notmatch "application/json") { throw "Proxy /health chưa hoạt động." }
} catch {
    throw "Hãy khởi động frontend trên cổng 1420 và backend trên cổng 8000. $($_.Exception.Message)"
}
Write-Host "Mở URL HTTPS bên dưới trên điện thoại và giữ cửa sổ này mở."
Write-Host "Thêm địa chỉ HTTPS chính xác vào CORS_ORIGINS trong backend/.env, rồi khởi động lại backend để dùng WSS."
Write-Host "Dùng bản npm run build + vite preview để thử PWA. Safari iOS: Chia sẻ > Thêm vào màn hình chính."
Write-Host "Chrome Android: Menu > Cài đặt ứng dụng hoặc Thêm vào màn hình chính."
Write-Host "Đăng nhập qua URL HTTPS, vào Nhóm > Mời bạn cùng phòng, rồi quét mã QR bằng điện thoại khác."
$tunnel = Get-Command cloudflared -ErrorAction SilentlyContinue
if ($tunnel) {
    & $tunnel.Source tunnel --url http://127.0.0.1:1420
} else {
    & npx.cmd --yes localtunnel --port 1420 --local-host 127.0.0.1
}
exit $LASTEXITCODE
