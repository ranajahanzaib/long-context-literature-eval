package main

import (
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func put(t *testing.T, root, name string, value any) {
	t.Helper()
	path := filepath.Join(root, name)
	if err := os.MkdirAll(filepath.Dir(path), 0700); err != nil {
		t.Fatal(err)
	}
	data, err := json.Marshal(value)
	if err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(path, data, 0600); err != nil {
		t.Fatal(err)
	}
}

func digest(s string) string {
	sum := sha256.Sum256([]byte(s))
	return hex.EncodeToString(sum[:])
}

func releaseFixture(t *testing.T, root, id, split string) {
	t.Helper()
	release := object{"release_id": id, "questions": []any{object{
		"question_id": "q-" + id, "book_id": "book-" + split, "split": split,
		"question": "Who carried the key?", "validation_status": "approved", "release_id": id,
	}}}
	data, err := canonical(release)
	if err != nil {
		t.Fatal(err)
	}
	put(t, root, "benchmarks/"+id+".json", object{"release": release, "sha256": digest(string(data))})
}

func fixtureAPI(t *testing.T) (string, http.Handler) {
	t.Helper()
	t.Setenv("LITERATURE_API_READ_TOKEN", "reader")
	t.Setenv("LITERATURE_API_ADMIN_TOKEN", "administrator")
	root := t.TempDir()
	for _, split := range []string{"train", "validation", "test"} {
		id := "book-" + split
		source := "Mara carried a key."
		sha := digest(source)
		put(t, root, "processed/"+split+"-manifest.json", object{"split": split, "books": []any{object{
			"book_id": id, "source_bytes": len(source), "source_sha256": sha, "segment_count": 1,
		}}})
		put(t, root, "processed/"+split+"/"+id+".json", object{"book_id": id, "source_sha256": sha, "segments": []any{object{
			"id": "seg-1", "book_id": id, "source_byte_start": 0, "source_byte_end": len(source), "text": source, "text_sha256": sha,
		}}})
		dir := filepath.Join(root, "raw", split)
		if err := os.MkdirAll(dir, 0700); err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(filepath.Join(dir, id+".txt"), []byte(source), 0600); err != nil {
			t.Fatal(err)
		}
		releaseFixture(t, root, "release-"+split, split)
	}
	put(t, root, "experiments/runs/run-1.json", object{"manifest": object{"run_id": "run-1", "split": "validation"}, "items": []any{}})
	put(t, root, "analysis/run-1.json", object{"manifest": object{"run_id": "run-1", "split": "validation"}, "overall": object{"completed": 1}})
	return root, newHandler(root)
}

func call(t *testing.T, h http.Handler, method, path, token, body string, want int) *httptest.ResponseRecorder {
	t.Helper()
	r := httptest.NewRequest(method, path, strings.NewReader(body))
	if token != "" {
		r.Header.Set("Authorization", "Bearer "+token)
	}
	w := httptest.NewRecorder()
	h.ServeHTTP(w, r)
	if w.Code != want {
		t.Fatalf("%s %s: got %d want %d: %s", method, path, w.Code, want, w.Body.String())
	}
	return w
}

func TestResearchAccessAndPagination(t *testing.T) {
	_, h := fixtureAPI(t)
	call(t, h, "GET", "/api/v1/corpus", "", "", 401)
	w := call(t, h, "GET", "/api/v1/corpus?limit=1&offset=1", "reader", "", 200)
	var result struct {
		Total int         `json:"total"`
		Items []bookEntry `json:"items"`
	}
	if err := json.Unmarshal(w.Body.Bytes(), &result); err != nil {
		t.Fatal(err)
	}
	if result.Total != 2 || len(result.Items) != 1 || result.Items[0].Split == "test" {
		t.Fatalf("unexpected page: %+v", result)
	}
	call(t, h, "GET", "/api/v1/corpus?limit=201", "reader", "", 400)
	call(t, h, "GET", "/api/v1/corpus/book-test", "reader", "", 404)
	call(t, h, "GET", "/api/v1/corpus/book-test", "administrator", "", 200)
	call(t, h, "GET", "/api/v1/benchmarks/release-test/questions", "reader", "", 404)
	call(t, h, "GET", "/api/v1/benchmarks/release-test/questions", "administrator", "", 200)
	call(t, h, "GET", "/api/v1/benchmarks/release-validation/questions?book_id=book-validation", "reader", "", 200)
	call(t, h, "GET", "/api/v1/benchmarks/release-validation/questions/q-release-validation", "reader", "", 200)
	segments := call(t, h, "GET", "/api/v1/corpus/book-validation/segments?q=carried", "reader", "", 200)
	if strings.Contains(segments.Body.String(), `"text":`) {
		t.Fatal("segment list contains source text")
	}
	download := call(t, h, "GET", "/api/v1/exports/benchmarks/release-validation", "reader", "", 200)
	var exported object
	if err := json.Unmarshal(download.Body.Bytes(), &exported); err != nil {
		t.Fatal(err)
	}
	if str(exported, "sha256") == "" || asObject(exported["release"]) == nil {
		t.Fatal("export is missing its checksum")
	}
	w = call(t, h, "GET", "/api/v1/exports/analysis/run-1", "reader", "", 200)
	if !strings.Contains(w.Header().Get("Content-Disposition"), "attachment") {
		t.Fatal("missing download header")
	}
	call(t, h, "GET", "/api/v1/experiments/run-1", "reader", "", 200)
	call(t, h, "GET", "/api/v1/openapi.json", "", "", 200)
	call(t, h, "DELETE", "/api/v1/corpus", "reader", "", 405)
}

func TestCanonicalMatchesFrozenExport(t *testing.T) {
	release := object{"release_id": "unicode", "questions": []any{object{
		"question_id": "q", "split": "validation", "release_id": "unicode", "validation_status": "approved",
		"question": "A < B & C " + string(rune(0x2028)) + " " + `\u2028`,
	}}}
	data, err := canonical(release)
	if err != nil {
		t.Fatal(err)
	}
	if digest(string(data)) != "2b7a2387d410d88d6614eb8917c674b894596cc544cf456889dc32d91163f190" {
		t.Fatalf("canonical checksum mismatch: %s", data)
	}
}

func TestEvidenceAndReleaseIntegrity(t *testing.T) {
	root, h := fixtureAPI(t)
	call(t, h, "GET", "/api/v1/evidence/book-validation/seg-1", "reader", "", 200)
	if err := os.WriteFile(filepath.Join(root, "raw", "validation", "book-validation.txt"), []byte("Mara carried a lock."), 0600); err != nil {
		t.Fatal(err)
	}
	call(t, h, "GET", "/api/v1/evidence/book-validation/seg-1", "reader", "", 500)
	put(t, root, "benchmarks/broken.json", object{"release": object{"release_id": "broken", "questions": []any{}}, "sha256": "wrong"})
	call(t, h, "GET", "/api/v1/benchmarks/broken", "reader", "", 500)
}

func TestCreatePlannedExperiment(t *testing.T) {
	root, h := fixtureAPI(t)
	body := `{"run_id":"planned-1","dataset_revision":"rev","benchmark_release":"release-validation","model_id":"model","phase":"development","split":"validation","execution_config":{"context":"lexical"}}`
	call(t, h, "POST", "/api/v1/experiments", "reader", body, 403)
	w := call(t, h, "POST", "/api/v1/experiments", "administrator", body, 201)
	if !strings.Contains(w.Body.String(), `"state":"planned"`) {
		t.Fatal(w.Body.String())
	}
	info, err := os.Stat(filepath.Join(root, "experiments", "requests", "planned-1.json"))
	if err != nil || info.Mode().Perm() != 0600 {
		t.Fatalf("request permissions: %v %v", info, err)
	}
	call(t, h, "POST", "/api/v1/experiments", "administrator", body, 409)
	call(t, h, "GET", "/api/v1/experiments/planned-1", "reader", "", 200)
	call(t, h, "POST", "/api/v1/experiments", "administrator", `{"unknown":true}`, 400)
	final := `{"run_id":"final-1","dataset_revision":"rev","benchmark_release":"release-test","model_id":"model","phase":"final","split":"test","execution_config":{"context":"full"},"comparison_releases":%s}`
	call(t, h, "POST", "/api/v1/experiments", "administrator", fmt.Sprintf(final, `[]`), 400)
	call(t, h, "POST", "/api/v1/experiments", "administrator", fmt.Sprintf(final, `["release-train","release-validation"]`), 201)
	call(t, h, "GET", "/api/v1/experiments/final-1", "reader", "", 404)
}

func TestResearchDisabledAndConflictingCredentials(t *testing.T) {
	t.Setenv("LITERATURE_API_READ_TOKEN", "")
	t.Setenv("LITERATURE_API_ADMIN_TOKEN", "")
	call(t, newHandler(t.TempDir()), "GET", "/api/v1/corpus", "", "", 503)
	t.Setenv("LITERATURE_API_READ_TOKEN", "same")
	t.Setenv("LITERATURE_API_ADMIN_TOKEN", "same")
	call(t, newHandler(t.TempDir()), "GET", "/api/v1/corpus", "same", "", 503)
}
