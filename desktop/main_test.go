package main

import (
	"io"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"testing/fstest"
)

func TestBackendURL(t *testing.T) {
	for _, input := range []string{defaultBackend, "http://[::1]:8000", "https://api.example.test", "https://api.example.test:8443/"} {
		if _, err := backendURL(input); err != nil {
			t.Errorf("backendURL(%q): %v", input, err)
		}
	}
	for _, input := range []string{"http://api.example.test", "https://api.example.test/private", "https://user@api.example.test", "https://api.example.test?mode=1", "https://api.example.test:65536", ""} {
		if _, err := backendURL(input); err == nil {
			t.Errorf("unexpected valid backend for %q", input)
		}
	}
}

const testHost = "127.0.0.1:24567"

func newTestLauncher(t *testing.T, upstream func(http.ResponseWriter, *http.Request)) *launcher {
	t.Helper()
	srv := httptest.NewServer(http.HandlerFunc(upstream))
	t.Cleanup(srv.Close)
	base, err := backendURL(srv.URL)
	if err != nil {
		t.Fatal(err)
	}
	l, err := newLauncher(fstest.MapFS{
		"index.html":  {Data: []byte("<title>DhruboBid AI</title><script>1</script>")},
		"favicon.svg": {Data: []byte("<svg></svg>")},
	}, testHost, base)
	if err != nil {
		t.Fatal(err)
	}
	return l
}

func localRequest(method, endpoint, body string) *http.Request {
	r := httptest.NewRequest(method, endpoint, strings.NewReader(body))
	r.Host = testHost
	r.RemoteAddr = "127.0.0.1:30000"
	return r
}

func TestEmbeddedRoutes(t *testing.T) {
	l := newTestLauncher(t, func(w http.ResponseWriter, r *http.Request) {
		t.Errorf("embedded UI reached upstream: %s", r.URL.Path)
	})
	for _, route := range []string{"/", "/login", "/workspace", "/analytics", "/favicon.svg"} {
		w := httptest.NewRecorder()
		l.ServeHTTP(w, localRequest("GET", route, ""))
		if w.Code != http.StatusOK || !strings.Contains(w.Header().Get("Content-Security-Policy"), "'sha256-") {
			t.Errorf("%s response: %d %#v", route, w.Code, w.Header())
		}
	}
	w := httptest.NewRecorder()
	l.ServeHTTP(w, localRequest("GET", "/missing", ""))
	if w.Code != http.StatusNotFound {
		t.Fatalf("unexpected route fallback: status %d", w.Code)
	}
}

func TestProxyAllowsWorkspaceFlowAndStripsHeaders(t *testing.T) {
	l := newTestLauncher(t, func(w http.ResponseWriter, r *http.Request) {
		if r.Method != "POST" || r.URL.Path != "/api/v1/drafts/generate" || r.URL.RawQuery != "mode=demo" {
			t.Errorf("wrong forwarded request: %s %s", r.Method, r.URL)
		}
		if r.Header.Get("Authorization") != "Bearer fixture" || r.Header.Get("Content-Type") != "application/json" {
			t.Errorf("required headers not forwarded: %#v", r.Header)
		}
		for _, key := range []string{"Cookie", "X-Company-Id", "X-Forwarded-Host", "X-Registration-Key", "Origin"} {
			if value := r.Header.Get(key); value != "" {
				t.Errorf("unexpected forwarded header %s", key)
			}
		}
		data, err := io.ReadAll(r.Body)
		if err != nil || string(data) != `{"tender_id":"gem:demo"}` {
			t.Errorf("wrong request body %q", data)
		}
		w.Header().Set("Set-Cookie", "secret=unwanted") // pragma: allowlist secret
		w.Header().Set("Access-Control-Allow-Origin", "*")
		w.Header().Set("Content-Type", "application/json")
		w.WriteHeader(http.StatusCreated)
		_, _ = w.Write([]byte(`{"status":"needs_review"}`))
	})
	r := localRequest("POST", "/api/v1/drafts/generate?mode=demo", `{"tender_id":"gem:demo"}`)
	r.Header.Set("Origin", "http://"+testHost)
	r.Header.Set("Sec-Fetch-Site", "same-origin")
	r.Header.Set("Authorization", "Bearer fixture")
	r.Header.Set("Content-Type", "application/json")
	r.Header.Set("Cookie", "local=session")
	r.Header.Set("X-Company-Id", "fixture")
	r.Header.Set("X-Forwarded-Host", "other")
	r.Header.Set("X-Registration-Key", "fixture")
	w := httptest.NewRecorder()
	l.ServeHTTP(w, r)
	if w.Code != http.StatusCreated || w.Header().Get("Set-Cookie") != "" || w.Header().Get("Access-Control-Allow-Origin") != "" {
		t.Fatalf("bad filtered response: %d %#v", w.Code, w.Header())
	}
}

func TestProxyRejectsUnapprovedRequests(t *testing.T) {
	l := newTestLauncher(t, func(w http.ResponseWriter, r *http.Request) {
		t.Errorf("denied request reached upstream: %s", r.URL)
	})
	tests := []struct {
		name, method, route, host, origin, site, peer string
		want                                          int
	}{
		{"host", "GET", "/api/v1/tenders", "localhost:24567", "", "", "", 403},
		{"peer", "GET", "/api/v1/tenders", "", "", "", "192.0.2.1:32000", 403},
		{"origin", "POST", "/api/v1/auth/login", "", "https://other.test", "", "", 403},
		{"absent origin", "POST", "/api/v1/auth/login", "", "", "", "", 403},
		{"cross-site", "GET", "/api/v1/tenders", "", "", "cross-site", "", 403},
		{"unrelated route", "GET", "/api/v1/unrelated", "", "", "", "", 404},
		{"operator import", "POST", "/api/v1/tenders/india/import", "", "http://" + testHost, "", "", 404},
		{"unknown method", "DELETE", "/api/v1/tenders", "", "http://" + testHost, "", "", 404},
	}
	for _, test := range tests {
		t.Run(test.name, func(t *testing.T) {
			r := localRequest(test.method, test.route, "")
			if test.host != "" {
				r.Host = test.host
			}
			if test.peer != "" {
				r.RemoteAddr = test.peer
			}
			r.Header.Set("Origin", test.origin)
			r.Header.Set("Sec-Fetch-Site", test.site)
			w := httptest.NewRecorder()
			l.ServeHTTP(w, r)
			if w.Code != test.want {
				t.Fatalf("status %d, want %d", w.Code, test.want)
			}
		})
	}
}

func TestProxyRejectsNonJSONAndRedirects(t *testing.T) {
	for _, status := range []int{http.StatusFound, http.StatusOK} {
		l := newTestLauncher(t, func(w http.ResponseWriter, r *http.Request) {
			w.Header().Set("Content-Type", "text/html")
			w.Header().Set("Location", "/elsewhere")
			w.WriteHeader(status)
		})
		w := httptest.NewRecorder()
		l.ServeHTTP(w, localRequest("GET", "/api/v1/tenders", ""))
		if w.Code != http.StatusBadGateway || w.Header().Get("Location") != "" {
			t.Errorf("unapproved response passed through: %d", w.Code)
		}
	}
}

func TestReadinessChecksRealBackendShape(t *testing.T) {
	const goodBody = `{"status":"ok","mongo":"ok"}`
	for _, tc := range []struct {
		contentType string
		body        string
		want        bool
	}{
		{"application/json", goodBody, true},
		{"text/html", "<title>some other page</title>", false},
		{"application/json", `{"status":"ok"}`, false},
	} {
		l := newTestLauncher(t, func(w http.ResponseWriter, r *http.Request) {
			if r.URL.Path != "/api/v1/health/ready" {
				t.Errorf("wrong readiness path %s", r.URL.Path)
			}
			w.Header().Set("Content-Type", tc.contentType)
			_, _ = w.Write([]byte(tc.body))
		})
		if got := l.backendReady(t.Context()); got != tc.want {
			t.Errorf("readiness result %t, want %t", got, tc.want)
		}
	}
}
