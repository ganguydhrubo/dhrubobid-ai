package main

import (
	"context"
	"crypto/sha256"
	"embed"
	"encoding/base64"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"html/template"
	"io"
	"io/fs"
	"net"
	"net/http"
	"net/http/httputil"
	"net/netip"
	"net/url"
	"os"
	"os/signal"
	"path"
	"regexp"
	"strconv"
	"strings"
	"time"
)

const (
	defaultBackend = "http://127.0.0.1:8000"
	version        = "0.1.0"
	apiPrefix      = "/api/v1"
	maxAPIBody     = 16 << 20
)

//go:embed dist
var resources embed.FS

var (
	inlineScript = regexp.MustCompile(`(?is)<script>(.*?)</script>`)
	publicAsset  = regexp.MustCompile(`^/(?:assets/[a-zA-Z0-9][a-zA-Z0-9._/-]*|favicon\.svg|licenses/[a-zA-Z0-9][a-zA-Z0-9._-]*)$`)
	resourceID   = regexp.MustCompile(`^[a-zA-Z0-9][-a-zA-Z0-9_.:@]{0,149}$`)
	statusPage   = template.Must(template.New("status").Parse(`<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>DhruboBid AI · Desktop status</title><link rel="icon" href="/favicon.svg"><style>body{background:#f4f7fc;color:#13233c;font:16px system-ui;margin:0;padding:2rem}main{background:white;border:1px solid #dce5f2;border-radius:1rem;margin:8vh auto;max-width:38rem;padding:2rem}h1{font-size:1.65rem}p{line-height:1.55}a{color:#1644a0;font-weight:650}ul{padding-left:1.25rem}code{overflow-wrap:anywhere}</style><main><img src="/favicon.svg" width="38" height="38" alt=""><h1>DhruboBid AI</h1>{{if .Ready}}<p>The configured backend is ready.</p>{{else}}<h2>Backend not ready</h2><p>The desktop interface is running. To sign in, match tenders, or draft a bid, start the FastAPI backend and its database, or configure the launcher to use your own HTTPS deployment.</p>{{end}}<p>Configured API: <code>{{.Backend}}</code></p><p><a href="/desktop-status">Check again</a> · <a href="/">Open workspace</a></p><p><a href="/licenses/DhruboBid-Source-LICENSE.txt">License</a> · <a href="/licenses/DhruboBid-NOTICE.txt">Notices</a> · <a href="/licenses/Frontend-THIRD-PARTY.txt">Frontend licenses</a> · <a href="/licenses/Go-LICENSE.txt">Go license</a></p></main></html>`))
)

type launcher struct {
	site      fs.FS
	index     []byte
	csp       string
	host      string
	origin    string
	upstream  *url.URL
	proxy     http.Handler
	transport *http.Transport
}

func backendURL(raw string) (*url.URL, error) {
	u, err := url.Parse(raw)
	if err != nil || u == nil || u.Opaque != "" || u.User != nil || u.Hostname() == "" ||
		u.RawQuery != "" || u.ForceQuery || u.Fragment != "" || strings.Contains(raw, "#") ||
		(u.Path != "" && u.Path != "/") || u.RawPath != "" {
		return nil, errors.New("backend must be an origin only, without credentials, path, query or fragment")
	}
	if u.Scheme != "https" {
		address, err := netip.ParseAddr(u.Hostname())
		if err != nil || !address.Unmap().IsLoopback() || u.Scheme != "http" {
			return nil, errors.New("backend must use HTTPS unless it is an explicit loopback IP")
		}
	}
	if port := u.Port(); port != "" {
		value, err := strconv.Atoi(port)
		if err != nil || value < 1 || value > 65535 {
			return nil, errors.New("invalid backend port")
		}
	}
	u.Path = ""
	return u, nil
}

func policy(index []byte) string {
	sources := "'self'"
	for _, block := range inlineScript.FindAllSubmatch(index, -1) {
		hash := sha256.Sum256(block[1])
		sources += " 'sha256-" + base64.StdEncoding.EncodeToString(hash[:]) + "'"
	}
	return "default-src 'none'; script-src " + sources +
		"; style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self'; connect-src 'self'; " +
		"base-uri 'none'; form-action 'self'; frame-ancestors 'none'; object-src 'none'"
}

func newLauncher(site fs.FS, host string, backend *url.URL) (*launcher, error) {
	index, err := fs.ReadFile(site, "index.html")
	if err != nil {
		return nil, fmt.Errorf("read embedded frontend: %w", err)
	}
	transport := &http.Transport{
		Proxy:                  nil,
		DialContext:            (&net.Dialer{Timeout: 5 * time.Second, KeepAlive: 30 * time.Second}).DialContext,
		ForceAttemptHTTP2:      true,
		MaxIdleConns:           8,
		MaxIdleConnsPerHost:    8,
		MaxConnsPerHost:        16,
		IdleConnTimeout:        60 * time.Second,
		TLSHandshakeTimeout:    8 * time.Second,
		ResponseHeaderTimeout:  165 * time.Second,
		MaxResponseHeaderBytes: 64 << 10,
	}
	l := &launcher{
		site: site, index: index, csp: policy(index), host: host,
		origin: "http://" + host, upstream: backend, transport: transport,
	}
	l.proxy = &httputil.ReverseProxy{
		Transport: transport,
		Rewrite: func(request *httputil.ProxyRequest) {
			request.SetURL(backend)
			request.Out.Header = make(http.Header)
			for _, header := range []string{"Authorization", "Accept", "Content-Type"} {
				if value := request.In.Header.Get(header); value != "" {
					request.Out.Header.Set(header, value)
				}
			}
			request.Out.Header.Set("User-Agent", "DhruboBid-AI-Desktop/"+version)
		},
		ModifyResponse: func(response *http.Response) error {
			if response.StatusCode >= 300 && response.StatusCode <= 399 {
				return errors.New("redirect from backend is not allowed")
			}
			contentType, _, _ := strings.Cut(response.Header.Get("Content-Type"), ";")
			if contentType != "application/json" && contentType != "application/problem+json" &&
				response.StatusCode != http.StatusNoContent {
				return errors.New("unexpected response type from backend")
			}
			clean := make(http.Header)
			for _, header := range []string{"Content-Type", "Content-Encoding", "Retry-After", "WWW-Authenticate"} {
				if value := response.Header.Get(header); value != "" {
					clean.Set(header, value)
				}
			}
			response.Header = clean
			return nil
		},
		ErrorHandler: func(w http.ResponseWriter, _ *http.Request, _ error) {
			writeError(w, http.StatusBadGateway, "Configured backend is unavailable or returned an unexpected response. Open /desktop-status to check the connection.")
		},
	}
	return l, nil
}

func writeError(w http.ResponseWriter, status int, detail string) {
	w.Header().Set("Content-Type", "application/json; charset=utf-8")
	w.WriteHeader(status)
	_ = json.NewEncoder(w).Encode(map[string]string{"detail": detail})
}

func isLoopback(remote string) bool {
	host, _, err := net.SplitHostPort(remote)
	if err != nil {
		return false
	}
	addr, err := netip.ParseAddr(host)
	return err == nil && addr.Unmap().IsLoopback()
}

func allowAPI(method, pathname string) bool {
	p := strings.TrimPrefix(pathname, apiPrefix+"/")
	if p == pathname || path.Clean(p) != p || strings.Contains(p, "\\") {
		return false
	}
	parts := strings.Split(p, "/")
	switch method {
	case http.MethodGet:
		switch p {
		case "health", "health/ready", "auth/me", "tenders", "matches", "awards",
			"analytics/pricing", "analytics/win-rates", "analytics/trends":
			return true
		}
		if len(parts) < 2 || !resourceID.MatchString(parts[1]) {
			return false
		}
		switch parts[0] {
		case "companies", "tenders":
			return len(parts) == 2
		case "drafts":
			return len(parts) == 2 || len(parts) == 3 && parts[2] == "trace"
		}
	case http.MethodPost:
		switch p {
		case "auth/login", "auth/demo", "companies", "matches/run", "drafts/generate":
			return true
		}
		if len(parts) != 3 || !resourceID.MatchString(parts[1]) {
			return false
		}
		switch parts[0] {
		case "tenders":
			return parts[2] == "ingest-doc" || parts[2] == "eligibility" || parts[2] == "analyze"
		case "drafts":
			return parts[2] == "review"
		}
	case http.MethodPut:
		return p == "companies/me"
	}
	return false
}

func (l *launcher) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	if !isLoopback(r.RemoteAddr) || r.Host != l.host || r.URL.IsAbs() {
		writeError(w, http.StatusForbidden, "Launcher accepts only its local browser origin.")
		return
	}
	w.Header().Set("Cache-Control", "no-store")
	w.Header().Set("Content-Security-Policy", l.csp)
	w.Header().Set("X-Content-Type-Options", "nosniff")
	w.Header().Set("Referrer-Policy", "no-referrer")
	w.Header().Set("X-Frame-Options", "DENY")
	w.Header().Set("Cross-Origin-Resource-Policy", "same-origin")
	if origin := r.Header.Get("Origin"); origin != "" && origin != l.origin {
		writeError(w, http.StatusForbidden, "Invalid browser origin.")
		return
	}

	p := r.URL.Path
	// Reject encoded separators and percent re-encoding before proxying. A path ID
	// may legitimately be percent-encoded by the frontend (e.g. "gem:123").
	escaped := strings.ToLower(r.URL.EscapedPath())
	if strings.ContainsAny(p, "\\%") || strings.Contains(escaped, "%2f") || path.Clean(p) != p {
		writeError(w, http.StatusBadRequest, "Invalid request path.")
		return
	}
	if p == apiPrefix || strings.HasPrefix(p, apiPrefix+"/") {
		if site := r.Header.Get("Sec-Fetch-Site"); site != "" && site != "same-origin" && site != "none" {
			writeError(w, http.StatusForbidden, "Cross-site API requests are not allowed.")
			return
		}
		if !allowAPI(r.Method, p) {
			writeError(w, http.StatusNotFound, "This route is not available through the desktop launcher.")
			return
		}
		if r.Method != http.MethodGet {
			if r.Header.Get("Origin") != l.origin {
				writeError(w, http.StatusForbidden, "An origin matching the local workspace is required.")
				return
			}
			if r.ContentLength > maxAPIBody {
				writeError(w, http.StatusRequestEntityTooLarge, "Request is too large.")
				return
			}
			r.Body = http.MaxBytesReader(w, r.Body, maxAPIBody)
		} else if r.ContentLength != 0 {
			writeError(w, http.StatusBadRequest, "This request does not accept a body.")
			return
		}
		l.proxy.ServeHTTP(w, r)
		return
	}
	if r.Method != http.MethodGet && r.Method != http.MethodHead {
		writeError(w, http.StatusMethodNotAllowed, "Method not allowed.")
		return
	}
	switch p {
	case "/", "/login", "/workspace", "/analytics":
		w.Header().Set("Content-Type", "text/html; charset=utf-8")
		if r.Method != http.MethodHead {
			_, _ = w.Write(l.index)
		}
	case "/desktop-status":
		w.Header().Set("Content-Type", "text/html; charset=utf-8")
		if r.Method != http.MethodHead {
			_ = statusPage.Execute(w, struct {
				Backend string
				Ready   bool
			}{l.upstream.String(), l.backendReady(r.Context())})
		}
	default:
		if !publicAsset.MatchString(p) {
			http.NotFound(w, r)
			return
		}
		file := strings.TrimPrefix(p, "/")
		stat, err := fs.Stat(l.site, file)
		if err != nil || stat.IsDir() {
			http.NotFound(w, r)
			return
		}
		http.ServeFileFS(w, r, l.site, file)
	}
}

func (l *launcher) backendReady(parent context.Context) bool {
	ctx, cancel := context.WithTimeout(parent, 3*time.Second)
	defer cancel()
	probe := *l.upstream
	probe.Path = apiPrefix + "/health/ready"
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, probe.String(), nil)
	if err != nil {
		return false
	}
	client := &http.Client{
		Transport:     l.transport,
		CheckRedirect: func(_ *http.Request, _ []*http.Request) error { return http.ErrUseLastResponse },
	}
	response, err := client.Do(req)
	if err != nil {
		return false
	}
	defer response.Body.Close()
	if response.StatusCode != http.StatusOK || !strings.HasPrefix(response.Header.Get("Content-Type"), "application/json") {
		return false
	}
	var health struct {
		Status string `json:"status"`
		Mongo  string `json:"mongo"`
	}
	return json.NewDecoder(io.LimitReader(response.Body, 4096)).Decode(&health) == nil && health.Status == "ok" && health.Mongo == "ok"
}

func smoke(server string) error {
	client := &http.Client{Timeout: 5 * time.Second, Transport: &http.Transport{Proxy: nil}}
	for name, want := range map[string]string{
		"/login":                                 "DhruboBid AI",
		"/favicon.svg":                           "DhruboBid AI",
		"/licenses/DhruboBid-Source-LICENSE.txt": "MIT License",
	} {
		response, err := client.Get(server + name)
		if err != nil {
			return err
		}
		body, err := io.ReadAll(io.LimitReader(response.Body, 1<<20))
		response.Body.Close()
		if err != nil || response.StatusCode != http.StatusOK || !strings.Contains(string(body), want) {
			return fmt.Errorf("embedded page failed: %s", name)
		}
	}
	return nil
}

func run(args []string) error {
	flags := flag.NewFlagSet("DhruboBid AI", flag.ContinueOnError)
	configured := os.Getenv("DHRUBOBID_BACKEND_URL")
	if configured == "" {
		configured = defaultBackend
	}
	backendArg := flags.String("backend", configured, "FastAPI origin; required HTTPS for non-loopback addresses")
	noBrowser := flags.Bool("no-browser", false, "Print the browser link but do not open it")
	showVersion := flags.Bool("version", false, "Print the launcher version")
	smokeTest := flags.Bool("smoke-test", false, "Serve and verify bundled files; no backend required")
	showLicense := flags.Bool("license", false, "Print the source license and attribution")
	if err := flags.Parse(args); errors.Is(err, flag.ErrHelp) {
		return nil
	} else if err != nil {
		return err
	}
	if flags.NArg() != 0 {
		return errors.New("unexpected positional arguments; run --help for usage")
	}
	if *showVersion {
		fmt.Println("DhruboBid AI Desktop", version)
		return nil
	}
	site, err := fs.Sub(resources, "dist")
	if err != nil {
		return err
	}
	if *showLicense {
		for _, name := range []string{"DhruboBid-Source-LICENSE.txt", "DhruboBid-NOTICE.txt"} {
			data, err := fs.ReadFile(site, "licenses/"+name)
			if err != nil {
				return err
			}
			fmt.Println(string(data))
		}
		return nil
	}

	backend, err := backendURL(*backendArg)
	if err != nil {
		return err
	}
	listener, err := net.Listen("tcp4", "127.0.0.1:0")
	if err != nil {
		return fmt.Errorf("start local workspace: %w", err)
	}
	defer listener.Close()
	l, err := newLauncher(site, listener.Addr().String(), backend)
	if err != nil {
		return err
	}
	defer l.transport.CloseIdleConnections()
	server := &http.Server{
		Handler: l, ReadHeaderTimeout: 5 * time.Second, ReadTimeout: 30 * time.Second,
		IdleTimeout: 30 * time.Second, WriteTimeout: 180 * time.Second, MaxHeaderBytes: 32 << 10,
	}
	result := make(chan error, 1)
	go func() { result <- server.Serve(listener) }()
	if *smokeTest {
		defer server.Close()
		if err := smoke(l.origin); err != nil {
			return err
		}
		fmt.Println("DhruboBid AI Desktop smoke test passed: embedded browser workspace and license served.")
		return nil
	}

	target := l.origin + "/desktop-status"
	if l.backendReady(context.Background()) {
		target = l.origin + "/"
		fmt.Println("Backend connected:", backend)
	} else {
		fmt.Println("Backend is not ready:", backend)
		fmt.Println("Start the DhruboBid AI FastAPI service and database, or set DHRUBOBID_BACKEND_URL.")
	}
	fmt.Println("Open this link:", target)
	fmt.Println("Keep this window open while using DhruboBid AI. Press Ctrl+C to stop.")
	if !*noBrowser {
		if err := openBrowser(target); err != nil {
			fmt.Fprintln(os.Stderr, "Open the link manually:", err)
		}
	}
	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt)
	defer stop()
	select {
	case err := <-result:
		if errors.Is(err, http.ErrServerClosed) {
			return nil
		}
		return err
	case <-ctx.Done():
		shutdown, cancel := context.WithTimeout(context.Background(), 3*time.Second)
		defer cancel()
		return server.Shutdown(shutdown)
	}
}

func main() {
	if err := run(os.Args[1:]); err != nil {
		fmt.Fprintln(os.Stderr, "DhruboBid AI Desktop:", err)
		os.Exit(1)
	}
}
