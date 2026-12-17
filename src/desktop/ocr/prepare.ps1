$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
$base = Split-Path -Parent $PSScriptRoot
$dest = Join-Path $base 'src-tauri\ocr-runtime'
$marker = Join-Path $dest 'READY-v2'
$log = Join-Path $PSScriptRoot 'prepare-pip.log'
if ((Test-Path $marker) -and (Test-Path (Join-Path $dest 'python.exe'))) { Copy-Item (Join-Path $PSScriptRoot 'worker.py') $dest -Force; Copy-Item (Join-Path $PSScriptRoot 'benchmark.py') $dest -Force; Write-Host 'OCR runtime ready'; exit 0 }
$tmp = Join-Path $base 'src-tauri\ocr-runtime-build'
$python = Join-Path $tmp 'python.exe'
$packages = Join-Path $tmp 'site-packages'
$bootstrap = Join-Path $tmp 'pip-bootstrap'
$resume = $false
if ((Test-Path $python) -and (Test-Path $packages) -and (-not (Test-Path $bootstrap)) -and (Test-Path (Join-Path $tmp 'python312._pth'))) {
    Write-Host 'Checking the existing project-local OCR runtime...'
    & $python -c 'import sys, rapidocr, onnxruntime, PIL, cv2; assert sys.version_info[:2] == (3, 12) and sys.maxsize > 2**32; assert onnxruntime.__version__ == ''1.24.4'' and ''DmlExecutionProvider'' in onnxruntime.get_available_providers()'
    $resume = ($LASTEXITCODE -eq 0)
}
if ($resume) {
    Write-Host 'OCR dependencies already installed. Resuming at step 3.'
} else {
    if (Test-Path $tmp) { Remove-Item -Recurse -Force $tmp }
    if (Test-Path $log) { Remove-Item -Force $log }
    New-Item -ItemType Directory -Path $tmp | Out-Null
    Write-Host '[1/4] Downloading project-local Python 3.12.10 x64...'
    $zip = Join-Path $tmp 'python.zip'
    Invoke-WebRequest -UseBasicParsing 'https://www.python.org/ftp/python/3.12.10/python-3.12.10-embed-amd64.zip' -OutFile $zip
    Expand-Archive $zip -DestinationPath $tmp -Force
    Remove-Item $zip
    $python = Join-Path $tmp 'python.exe'
    $packages = Join-Path $tmp 'site-packages'
    $bootstrap = Join-Path $tmp 'pip-bootstrap'
    New-Item -ItemType Directory -Path $packages,$bootstrap | Out-Null
    # Only the embedded interpreter is ever executed. The pip wheel is a build tool.
    @('python312.zip','.','site-packages','pip-bootstrap','import site') | Set-Content -Encoding ascii (Join-Path $tmp 'python312._pth')
    & $python -c 'import sys; print(sys.executable); assert sys.version_info[:2] == (3, 12) and sys.maxsize > 2**32'
    if ($LASTEXITCODE -ne 0) { throw 'Embedded Python failed to start' }
    Write-Host '[2/4] Installing packages into project-local site-packages...'
    $release = Invoke-RestMethod -Uri 'https://pypi.org/pypi/pip/25.3/json'
    $wheel = $release.urls | Where-Object { $_.filename -eq 'pip-25.3-py3-none-any.whl' } | Select-Object -First 1
    if (-not $wheel -or ([Uri]$wheel.url).Scheme -ne 'https' -or ([Uri]$wheel.url).Host -ne 'files.pythonhosted.org') { throw 'Official pip wheel not found' }
    $pipZip = Join-Path $tmp 'pip-bootstrap.zip'
    Invoke-WebRequest -UseBasicParsing $wheel.url -OutFile $pipZip
    if ((Get-FileHash $pipZip -Algorithm SHA256).Hash.ToLowerInvariant() -ne '9655943313a94722b7774661c21049070f6bbb0a1516bf02f7c8d5d9201514cd') { throw 'pip wheel hash mismatch' }
    Expand-Archive $pipZip -DestinationPath $bootstrap -Force
    Remove-Item $pipZip
    # Disable all pip configuration files and persistent caches for this child process.
    $env:PIP_CONFIG_FILE = 'NUL'
    & $python -m pip --isolated --disable-pip-version-check --no-cache-dir --no-input --log $log install --index-url https://pypi.org/simple --ignore-installed --only-binary=:all: --target $packages 'rapidocr==3.9.2' 'onnxruntime-directml==1.24.4' 'Pillow==11.3.0'
    if ($LASTEXITCODE -ne 0) { throw "OCR dependencies failed. Full pip log: $log" }
    # Remove build-only pip and keep the runtime isolated from system Python paths.
    @('python312.zip','.','site-packages','import site') | Set-Content -Encoding ascii (Join-Path $tmp 'python312._pth')
    Remove-Item -Recurse -Force $bootstrap
    & $python -c 'import rapidocr, onnxruntime, PIL, cv2; assert onnxruntime.__version__ == ''1.24.4'' and ''DmlExecutionProvider'' in onnxruntime.get_available_providers()'
    if ($LASTEXITCODE -ne 0) { throw 'OCR imports failed in the embedded runtime' }
}
Write-Host '[3/4] Downloading and verifying OCR models...'
New-Item -ItemType Directory -Force -Path (Join-Path $tmp 'models') | Out-Null
$root = 'https://www.modelscope.cn/models/RapidAI/RapidOCR/resolve/v3.10.0/onnx/'
$models = @(
 @('PP-OCRv5/det/ch_PP-OCRv5_det_server.onnx','det.onnx','0f8846b1d4bba223a2a2f9d9b44022fbc22cc019051a602b41a7fda9667e4cad'),
 @('PP-OCRv5/rec/cyrillic_PP-OCRv5_rec_mobile.onnx','rec.onnx','90f761b4bfcce0c8c561c0cb5c887b0971d3ec01c32164bdf7374a35b0982711'),
 @('PP-OCRv4/cls/ch_ppocr_mobile_v2.0_cls_mobile.onnx','cls.onnx','e47acedf663230f8863ff1ab0e64dd2d82b838fceb5957146dab185a89d6215c')
)
foreach ($m in $models) {
 $file = Join-Path $tmp ('models\'+$m[1])
 if ((Test-Path $file) -and ((Get-FileHash $file -Algorithm SHA256).Hash.ToLowerInvariant() -eq $m[2])) { Write-Host ('Already verified: '+$m[1]); continue }
 Invoke-WebRequest -UseBasicParsing ($root+$m[0]) -OutFile $file
 if ((Get-FileHash $file -Algorithm SHA256).Hash.ToLowerInvariant() -ne $m[2]) { throw ('Model hash mismatch: '+$m[1]) }
}
Copy-Item (Join-Path $PSScriptRoot 'worker.py') $tmp
Copy-Item (Join-Path $PSScriptRoot 'benchmark.py') $tmp
Copy-Item (Join-Path $PSScriptRoot 'MODELS.txt') $tmp
Write-Host '[4/4] Running Russian/English OCR smoke test...'
& $python (Join-Path $tmp 'worker.py') --check
if ($LASTEXITCODE -ne 0) { throw 'OCR smoke test failed' }
& $python (Join-Path $tmp 'worker.py') --check --cpu
if ($LASTEXITCODE -ne 0) { throw 'CPU OCR fallback smoke test failed' }
Set-Content -Encoding ascii (Join-Path $tmp 'READY-v2') 'OK'
if (Test-Path $dest) { Remove-Item -Recurse -Force $dest }
Move-Item $tmp $dest
Write-Host 'OCR runtime prepared. Included in the Tauri installer.'
