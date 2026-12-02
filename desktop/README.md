# DhruboBid AI Desktop for Windows

A portable Windows x64 launcher. It embeds the production browser UI, listens only on an automatically selected loopback port, and opens your default browser. No administrator access, installation, or browser extension is required. The console must remain open while you use the workspace.

**The executable does not include FastAPI, MongoDB, public tender records, or AI credentials.** It connects to a running DhruboBid AI backend. A copy alone cannot generate real proposals or load live tender data.

## Run on Windows

1. Start your own backend and database using [the deployment guide](../docs/DEPLOYMENT.md), or use the HTTPS origin of your deployed DhruboBid AI instance.
2. With a local FastAPI backend at `http://127.0.0.1:8000`, double-click `DhruboBid-AI-windows-x64.exe`. For a remote backend, open PowerShell in the download directory and run:

   ```powershell
   .\DhruboBid-AI-windows-x64.exe --backend "https://YOUR-REAL-BACKEND-ORIGIN"
   ```

   You may instead set the `DHRUBOBID_BACKEND_URL` environment variable. Use only a backend you control and trust. Pass the origin only, with no `/api/v1` suffix. No remote origin is configured in the download.
3. Sign in with a company account from that backend. If the backend is not ready, the browser opens a status page. After starting the backend, refresh the status and select **Open workspace**.
4. Close the console or press Ctrl+C when finished. A new loopback port on each run means browser session state is not reused; sign in again after restarting.

The launcher does not proxy platform-wide imports, tenant provisioning, Swagger, or arbitrary server paths. Use a trusted operator session with the API directly for those tasks. The workspace never submits a bid.

Release binaries are not Authenticode-signed unless stated on the release page. Verify the published SHA-256 checksum before running an unsigned binary. Do not bypass a system security policy to run it.

## Build and test

Install Node 22.12+ and Go 1.26+ (use a current Go patch release). From the repository root in PowerShell:

```powershell
Push-Location frontend
npm ci
$env:VITE_API_BASE = "/api/v1"
npm run build
Pop-Location
node desktop/prepare.mjs
Push-Location desktop
go test ./...
$env:CGO_ENABLED = "0"
go build -trimpath -ldflags "-s -w" -o DhruboBid-AI-windows-x64.exe .
.\DhruboBid-AI-windows-x64.exe --smoke-test
Get-FileHash .\DhruboBid-AI-windows-x64.exe -Algorithm SHA256
Pop-Location
```

On another platform, set `GOOS=windows GOARCH=amd64 CGO_ENABLED=0` for the build. Run the cross-platform unit tests without `GOOS=windows` on the host; Windows smoke tests must run natively on Windows. `--smoke-test` serves and checks the bundled UI and license without any external backend. `--no-browser` prints the local browser URL without opening it.

The source license is included inside the executable and printed by `--license`. Notices are also available from the launcher's `/desktop-status` page.
