package main

import (
	"bytes"
	"crypto/sha256"
	"crypto/subtle"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"os"
	"path/filepath"
	"regexp"
	"sort"
	"strconv"
	"strings"
	"time"
)

var resourceID = regexp.MustCompile(`^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$`)

type researchAPI struct {
	root, readToken, adminToken string
}

type bookEntry struct {
	ID       string `json:"book_id"`
	Split    string `json:"split"`
	SHA      string `json:"source_sha256"`
	Bytes    int64  `json:"source_bytes"`
	Segments int    `json:"segment_count"`
}

type object = map[string]any

func (a researchAPI) artifactCounts() (int, int) {
	questions := map[string]bool{}
	ids, _ := a.files("benchmarks")
	for _, id := range ids {
		release, ok, err := a.release(id, true)
		if err != nil || !ok {
			continue
		}
		for _, raw := range array(release["questions"]) {
			q := asObject(raw)
			if str(q, "validation_status") == "approved" && str(q, "question_id") != "" {
				questions[str(q, "question_id")] = true
			}
		}
	}
	runs := 0
	ids, _ = a.files("experiments/runs")
	for _, id := range ids {
		run, ok, err := a.runArtifact("experiments/runs", id, true)
		if err == nil && ok && str(asObject(run["manifest"]), "run_kind") == "measured" {
			items := array(run["items"])
			complete := len(items) > 0
			for _, item := range items {
				if asObject(asObject(item)["prediction"]) == nil {
					complete = false
					break
				}
			}
			if complete {
				runs++
			}
		}
	}
	return len(questions), runs
}

func send(w http.ResponseWriter, status int, value any) {
	w.Header().Set("Content-Type", "application/json; charset=utf-8")
	w.Header().Set("Cache-Control", "no-store")
	w.WriteHeader(status)
	_ = json.NewEncoder(w).Encode(value)
}

func problem(w http.ResponseWriter, status int, message string) {
	send(w, status, object{"error": message})
}

func equalToken(got, want string) bool {
	return want != "" && subtle.ConstantTimeCompare([]byte(got), []byte(want)) == 1
}

func (a researchAPI) authorize(w http.ResponseWriter, r *http.Request) (bool, bool) {
	if a.readToken != "" && a.readToken == a.adminToken {
		problem(w, http.StatusServiceUnavailable, "research credentials must be distinct")
		return false, false
	}
	if a.readToken == "" && a.adminToken == "" {
		problem(w, http.StatusServiceUnavailable, "research access is not configured")
		return false, false
	}
	token, ok := strings.CutPrefix(r.Header.Get("Authorization"), "Bearer ")
	if ok && equalToken(token, a.adminToken) {
		return true, true
	}
	if ok && equalToken(token, a.readToken) {
		return true, false
	}
	w.Header().Set("WWW-Authenticate", "Bearer")
	problem(w, http.StatusUnauthorized, "valid bearer credentials required")
	return false, false
}

func readObject(path string) (object, error) {
	f, err := os.Open(path)
	if err != nil {
		return nil, err
	}
	defer f.Close()
	dec := json.NewDecoder(io.LimitReader(f, 512<<20))
	dec.UseNumber()
	var value object
	if err := dec.Decode(&value); err != nil {
		return nil, err
	}
	if value == nil {
		return nil, errors.New("expected JSON object")
	}
	var extra any
	if err := dec.Decode(&extra); err != io.EOF {
		return nil, errors.New("trailing JSON")
	}
	return value, nil
}

func asObject(v any) object                 { m, _ := v.(map[string]any); return m }
func str(m object, key string) string       { s, _ := m[key].(string); return s }
func array(v any) []any                     { a, _ := v.([]any); return a }
func validSplit(s string) bool              { return s == "train" || s == "validation" || s == "test" }
func visible(split string, admin bool) bool { return validSplit(split) && (split != "test" || admin) }

func (a researchAPI) books() ([]bookEntry, error) {
	files, err := filepath.Glob(filepath.Join(a.root, "processed", "*-manifest.json"))
	if err != nil {
		return nil, err
	}
	result := []bookEntry{}
	seen := map[string]bool{}
	for _, file := range files {
		m, err := readObject(file)
		if err != nil {
			return nil, err
		}
		split := str(m, "split")
		if !validSplit(split) {
			continue
		}
		for _, raw := range array(m["books"]) {
			b := asObject(raw)
			id := str(b, "book_id")
			if !resourceID.MatchString(id) || seen[id] {
				return nil, errors.New("invalid or duplicate book")
			}
			seen[id] = true
			bytes, _ := strconv.ParseInt(fmt.Sprint(b["source_bytes"]), 10, 64)
			segments, _ := strconv.Atoi(fmt.Sprint(b["segment_count"]))
			result = append(result, bookEntry{id, split, str(b, "source_sha256"), bytes, segments})
		}
	}
	sort.Slice(result, func(i, j int) bool { return result[i].ID < result[j].ID })
	return result, nil
}

func (a researchAPI) book(id string, admin bool) (bookEntry, bool, error) {
	books, err := a.books()
	if err != nil {
		return bookEntry{}, false, err
	}
	for _, b := range books {
		if b.ID == id && visible(b.Split, admin) {
			return b, true, nil
		}
	}
	return bookEntry{}, false, nil
}

func (a researchAPI) bookData(b bookEntry) (object, error) {
	m, err := readObject(filepath.Join(a.root, "processed", b.Split, b.ID+".json"))
	if err != nil {
		return nil, err
	}
	if str(m, "book_id") != b.ID || str(m, "source_sha256") != b.SHA {
		return nil, errors.New("book provenance mismatch")
	}
	return m, nil
}

func (a researchAPI) source(b bookEntry) ([]byte, error) {
	path := filepath.Join(a.root, "raw", b.Split, b.ID+".txt")
	info, err := os.Stat(path)
	if err != nil {
		return nil, err
	}
	if !info.Mode().IsRegular() || info.Size() != b.Bytes || info.Size() > 512<<20 {
		return nil, errors.New("invalid source size")
	}
	data, err := os.ReadFile(path)
	if err != nil {
		return nil, err
	}
	sum := sha256.Sum256(data)
	if hex.EncodeToString(sum[:]) != b.SHA {
		return nil, errors.New("source checksum mismatch")
	}
	return data, nil
}

func (a researchAPI) files(dir string) ([]string, error) {
	entries, err := os.ReadDir(filepath.Join(a.root, dir))
	if os.IsNotExist(err) {
		return []string{}, nil
	}
	if err != nil {
		return nil, err
	}
	ids := []string{}
	for _, e := range entries {
		if e.IsDir() || !e.Type().IsRegular() || filepath.Ext(e.Name()) != ".json" {
			continue
		}
		id := strings.TrimSuffix(e.Name(), ".json")
		if resourceID.MatchString(id) {
			ids = append(ids, id)
		}
	}
	sort.Strings(ids)
	return ids, nil
}

// Canonical JSON follows the frozen export's sorted-key, compact representation.
func canonical(v any) ([]byte, error) {
	var buf bytes.Buffer
	enc := json.NewEncoder(&buf)
	enc.SetEscapeHTML(false)
	if err := enc.Encode(v); err != nil {
		return nil, err
	}
	data := bytes.TrimSuffix(buf.Bytes(), []byte("\n"))
	// The frozen export uses UTF-8 for line and paragraph separators.
	var out bytes.Buffer
	for i := 0; i < len(data); {
		if data[i] != '\\' {
			out.WriteByte(data[i])
			i++
			continue
		}
		start := i
		for i < len(data) && data[i] == '\\' {
			i++
		}
		n := i - start
		if n%2 == 1 && i+5 <= len(data) && (string(data[i:i+5]) == "u2028" || string(data[i:i+5]) == "u2029") {
			out.Write(data[start : i-1])
			if string(data[i:i+5]) == "u2028" {
				out.WriteRune('\u2028')
			} else {
				out.WriteRune('\u2029')
			}
			i += 5
		} else {
			out.Write(data[start:i])
		}
	}
	return out.Bytes(), nil
}

func (a researchAPI) release(id string, admin bool) (object, bool, error) {
	m, err := readObject(filepath.Join(a.root, "benchmarks", id+".json"))
	if os.IsNotExist(err) {
		return nil, false, nil
	}
	if err != nil {
		return nil, false, err
	}
	release := asObject(m["release"])
	if str(release, "release_id") != id {
		return nil, false, errors.New("release identity mismatch")
	}
	data, err := canonical(release)
	if err != nil {
		return nil, false, err
	}
	sum := sha256.Sum256(data)
	if hex.EncodeToString(sum[:]) != str(m, "sha256") {
		return nil, false, errors.New("release checksum mismatch")
	}
	for _, q := range array(release["questions"]) {
		question := asObject(q)
		if str(question, "validation_status") != "approved" || str(question, "release_id") != id {
			return nil, false, errors.New("invalid release question")
		}
		if !visible(str(question, "split"), admin) {
			return nil, false, nil
		}
	}
	return release, true, nil
}

func page(w http.ResponseWriter, r *http.Request, items []any) {
	limit, offset := 50, 0
	for key, target := range map[string]*int{"limit": &limit, "offset": &offset} {
		if value := r.URL.Query().Get(key); value != "" {
			n, err := strconv.Atoi(value)
			if err != nil || n < 0 || (key == "limit" && (n < 1 || n > 200)) {
				problem(w, http.StatusBadRequest, "invalid pagination")
				return
			}
			*target = n
		}
	}
	total := len(items)
	if offset > total {
		offset = total
	}
	end := offset + limit
	if end > total {
		end = total
	}
	send(w, http.StatusOK, object{"items": items[offset:end], "total": total, "limit": limit, "offset": offset})
}

func matches(value, filter string) bool {
	return filter == "" || strings.Contains(strings.ToLower(value), strings.ToLower(filter))
}

func (a researchAPI) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	ok, admin := a.authorize(w, r)
	if !ok {
		return
	}
	path := strings.TrimPrefix(r.URL.Path, "/api/v1/")
	parts := strings.Split(path, "/")
	for _, p := range parts {
		if !resourceID.MatchString(p) {
			problem(w, 404, "resource not found")
			return
		}
	}
	if len(parts) == 1 && parts[0] == "experiments" && r.Method == http.MethodPost {
		if !admin {
			problem(w, 403, "administrator access required")
			return
		}
		a.createExperiment(w, r, admin)
		return
	}
	if r.Method != http.MethodGet {
		w.Header().Set("Allow", "GET")
		if path == "experiments" {
			w.Header().Set("Allow", "GET, POST")
		}
		problem(w, 405, "method not allowed")
		return
	}
	export := false
	if len(parts) == 3 && parts[0] == "exports" {
		export = true
		parts = parts[1:]
	}
	if export && (parts[0] == "corpus" || parts[0] == "benchmarks") {
		var value any
		if parts[0] == "corpus" {
			book, found, err := a.book(parts[1], admin)
			if err != nil {
				problem(w, 500, "artifact could not be read")
				return
			}
			if !found {
				problem(w, 404, "resource not found")
				return
			}
			data, err := a.bookData(book)
			if err != nil {
				problem(w, 500, "artifact could not be read")
				return
			}
			value = data
		} else {
			release, found, err := a.release(parts[1], admin)
			if err != nil {
				problem(w, 500, "artifact could not be read")
				return
			}
			if !found {
				problem(w, 404, "resource not found")
				return
			}
			data, err := canonical(release)
			if err != nil {
				problem(w, 500, "artifact could not be encoded")
				return
			}
			sum := sha256.Sum256(data)
			value = object{"release": release, "sha256": hex.EncodeToString(sum[:])}
		}
		w.Header().Set("Content-Disposition", fmt.Sprintf("attachment; filename=\"%s-%s.json\"", parts[0], parts[1]))
		send(w, 200, value)
		return
	}
	if export && parts[0] != "experiments" && parts[0] != "analysis" {
		problem(w, 404, "resource not found")
		return
	}
	// Buffer exports so errors retain their normal response status.
	if export {
		rec := &capture{header: make(http.Header)}
		a.get(rec, r, parts, admin)
		if rec.status == 200 {
			w.Header().Set("Content-Disposition", fmt.Sprintf("attachment; filename=\"%s-%s.json\"", parts[0], parts[1]))
		}
		for k, vs := range rec.header {
			for _, v := range vs {
				w.Header().Add(k, v)
			}
		}
		w.WriteHeader(rec.status)
		_, _ = w.Write(rec.body.Bytes())
		return
	}
	a.get(w, r, parts, admin)
}

type capture struct {
	header http.Header
	status int
	body   bytes.Buffer
}

func (c *capture) Header() http.Header { return c.header }
func (c *capture) WriteHeader(status int) {
	if c.status == 0 {
		c.status = status
	}
}
func (c *capture) Write(p []byte) (int, error) {
	if c.status == 0 {
		c.status = 200
	}
	return c.body.Write(p)
}

func (a researchAPI) get(w http.ResponseWriter, r *http.Request, p []string, admin bool) {
	q := r.URL.Query()
	fail := func(err error) {
		if err != nil {
			problem(w, 500, "artifact could not be read")
			return
		}
		problem(w, 404, "resource not found")
	}
	switch p[0] {
	case "corpus":
		if len(p) == 1 {
			books, err := a.books()
			if err != nil {
				fail(err)
				return
			}
			items := []any{}
			for _, b := range books {
				if visible(b.Split, admin) && (q.Get("split") == "" || q.Get("split") == b.Split) && matches(b.ID, q.Get("q")) {
					items = append(items, b)
				}
			}
			page(w, r, items)
			return
		}
		if len(p) == 2 {
			b, ok, err := a.book(p[1], admin)
			if err != nil || !ok {
				fail(err)
				return
			}
			send(w, 200, b)
			return
		}
		if len(p) == 3 && p[2] == "segments" {
			b, ok, err := a.book(p[1], admin)
			if err != nil || !ok {
				fail(err)
				return
			}
			m, err := a.bookData(b)
			if err != nil {
				fail(err)
				return
			}
			items := []any{}
			for _, raw := range array(m["segments"]) {
				segment := asObject(raw)
				if (q.Get("kind") == "" || str(segment, "kind") == q.Get("kind")) && matches(str(segment, "text"), q.Get("q")) {
					delete(segment, "text")
					items = append(items, segment)
				}
			}
			page(w, r, items)
			return
		}
	case "evidence":
		if len(p) == 3 {
			b, ok, err := a.book(p[1], admin)
			if err != nil || !ok {
				fail(err)
				return
			}
			m, err := a.bookData(b)
			if err != nil {
				fail(err)
				return
			}
			for _, raw := range array(m["segments"]) {
				s := asObject(raw)
				if str(s, "id") != p[2] {
					continue
				}
				source, err := a.source(b)
				if err != nil {
					fail(err)
					return
				}
				start, e1 := strconv.ParseInt(fmt.Sprint(s["source_byte_start"]), 10, 64)
				end, e2 := strconv.ParseInt(fmt.Sprint(s["source_byte_end"]), 10, 64)
				if e1 != nil || e2 != nil || start < 0 || end <= start || end > int64(len(source)) {
					fail(errors.New("invalid segment range"))
					return
				}
				passage := source[start:end]
				sum := sha256.Sum256(passage)
				if str(s, "book_id") != b.ID || string(passage) != str(s, "text") || hex.EncodeToString(sum[:]) != str(s, "text_sha256") {
					fail(errors.New("segment checksum mismatch"))
					return
				}
				send(w, 200, s)
				return
			}
			fail(nil)
			return
		}
	case "benchmarks":
		if len(p) == 1 {
			ids, err := a.files("benchmarks")
			if err != nil {
				fail(err)
				return
			}
			items := []any{}
			for _, id := range ids {
				m, ok, err := a.release(id, admin)
				if err != nil {
					fail(err)
					return
				}
				if !ok {
					continue
				}
				if matches(id, q.Get("q")) {
					items = append(items, object{"release_id": id, "question_count": len(array(m["questions"]))})
				}
			}
			page(w, r, items)
			return
		}
		if len(p) == 2 || (len(p) >= 3 && p[2] == "questions" && len(p) <= 4) {
			m, ok, err := a.release(p[1], admin)
			if err != nil || !ok {
				fail(err)
				return
			}
			if len(p) == 2 {
				send(w, 200, m)
				return
			}
			if len(p) == 4 {
				for _, raw := range array(m["questions"]) {
					if str(asObject(raw), "question_id") == p[3] {
						send(w, 200, raw)
						return
					}
				}
				fail(nil)
				return
			}
			items := []any{}
			for _, raw := range array(m["questions"]) {
				item := asObject(raw)
				if (q.Get("split") == "" || str(item, "split") == q.Get("split")) && (q.Get("book_id") == "" || str(item, "book_id") == q.Get("book_id")) && matches(str(item, "question"), q.Get("q")) {
					items = append(items, raw)
				}
			}
			page(w, r, items)
			return
		}
	case "experiments", "analysis":
		dir := "experiments/runs"
		if p[0] == "analysis" {
			dir = "analysis"
		}
		if len(p) == 1 {
			ids, err := a.files(dir)
			if err != nil {
				fail(err)
				return
			}
			items := []any{}
			for _, id := range ids {
				m, ok, err := a.runArtifact(dir, id, admin)
				if err != nil {
					fail(err)
					return
				}
				if !ok {
					continue
				}
				manifest := asObject(m["manifest"])
				if matches(id, q.Get("q")) && (q.Get("split") == "" || str(manifest, "split") == q.Get("split")) {
					items = append(items, object{"id": id, "manifest": manifest})
				}
			}
			if p[0] == "experiments" {
				requests, err := a.files("experiments/requests")
				if err != nil {
					fail(err)
					return
				}
				for _, id := range requests {
					m, ok, err := a.runArtifact("experiments/requests", id, admin)
					if err != nil {
						fail(err)
						return
					}
					if !ok {
						continue
					}
					manifest := asObject(m["manifest"])
					if matches(id, q.Get("q")) && (q.Get("split") == "" || str(manifest, "split") == q.Get("split")) {
						items = append(items, object{"id": id, "manifest": manifest, "state": "planned"})
					}
				}
			}
			page(w, r, items)
			return
		}
		if len(p) == 2 {
			m, ok, err := a.runArtifact(dir, p[1], admin)
			if err != nil {
				fail(err)
				return
			}
			if !ok && p[0] == "experiments" {
				m, ok, err = a.runArtifact("experiments/requests", p[1], admin)
			}
			if err != nil || !ok {
				fail(err)
				return
			}
			send(w, 200, m)
			return
		}
	}
	fail(nil)
}

func (a researchAPI) runArtifact(dir, id string, admin bool) (object, bool, error) {
	m, err := readObject(filepath.Join(a.root, dir, id+".json"))
	if os.IsNotExist(err) {
		return nil, false, nil
	}
	if err != nil {
		return nil, false, err
	}
	manifest := asObject(m["manifest"])
	if str(manifest, "run_id") != id {
		return nil, false, errors.New("run identity mismatch")
	}
	if !visible(str(manifest, "split"), admin) {
		return nil, false, nil
	}
	return m, true, nil
}

type experimentRequest struct {
	RunID              string   `json:"run_id"`
	DatasetRevision    string   `json:"dataset_revision"`
	BenchmarkRelease   string   `json:"benchmark_release"`
	ModelID            string   `json:"model_id"`
	Phase              string   `json:"phase"`
	Split              string   `json:"split"`
	ExecutionConfig    object   `json:"execution_config"`
	ComparisonReleases []string `json:"comparison_releases,omitempty"`
}

func (a researchAPI) createExperiment(w http.ResponseWriter, r *http.Request, admin bool) {
	var req experimentRequest
	dec := json.NewDecoder(http.MaxBytesReader(w, r.Body, 1<<20))
	dec.DisallowUnknownFields()
	if err := dec.Decode(&req); err != nil {
		problem(w, 400, "invalid experiment request")
		return
	}
	var extra any
	if dec.Decode(&extra) != io.EOF {
		problem(w, 400, "invalid experiment request")
		return
	}
	if !resourceID.MatchString(req.RunID) || !resourceID.MatchString(req.BenchmarkRelease) || strings.TrimSpace(req.DatasetRevision) == "" || strings.TrimSpace(req.ModelID) == "" || len(req.ExecutionConfig) == 0 || !visible(req.Split, admin) || (req.Phase != "development" && req.Phase != "final") || (req.Phase == "final") != (req.Split == "test") {
		problem(w, 400, "invalid experiment fields or split")
		return
	}
	release, ok, err := a.release(req.BenchmarkRelease, admin)
	if err != nil {
		problem(w, 500, "release could not be read")
		return
	}
	if !ok {
		problem(w, 404, "release not found")
		return
	}
	count := 0
	for _, q := range array(release["questions"]) {
		if str(asObject(q), "split") == req.Split && str(asObject(q), "validation_status") == "approved" {
			count++
		}
	}
	if count == 0 {
		problem(w, 400, "release has no approved questions for split")
		return
	}
	comparisonSplits := map[string]bool{}
	seenReleases := map[string]bool{req.BenchmarkRelease: true}
	for _, id := range req.ComparisonReleases {
		if !resourceID.MatchString(id) || seenReleases[id] {
			problem(w, 400, "invalid comparison release")
			return
		}
		seenReleases[id] = true
		other, found, err := a.release(id, admin)
		if err != nil {
			problem(w, 500, "comparison release could not be read")
			return
		}
		if !found {
			problem(w, 404, "comparison release not found")
			return
		}
		for _, q := range array(other["questions"]) {
			split := str(asObject(q), "split")
			if split == req.Split || (req.Phase == "development" && split == "test") {
				problem(w, 400, "invalid comparison split")
				return
			}
			comparisonSplits[split] = true
		}
	}
	if req.Phase == "final" && (!comparisonSplits["train"] || !comparisonSplits["validation"] || len(comparisonSplits) != 2) {
		problem(w, 400, "final experiments require train and validation comparisons")
		return
	}
	if _, err := os.Stat(filepath.Join(a.root, "experiments", "runs", req.RunID+".json")); err == nil {
		problem(w, 409, "run ID already exists")
		return
	}
	dir := filepath.Join(a.root, "experiments", "requests")
	if err := os.MkdirAll(dir, 0700); err != nil {
		problem(w, 500, "request could not be stored")
		return
	}
	path := filepath.Join(dir, req.RunID+".json")
	f, err := os.CreateTemp(dir, ".request-*")
	if err != nil {
		problem(w, 500, "request could not be stored")
		return
	}
	defer os.Remove(f.Name())
	manifest := object{"run_id": req.RunID, "dataset_revision": req.DatasetRevision, "benchmark_release": req.BenchmarkRelease, "model_id": req.ModelID, "phase": req.Phase, "split": req.Split, "execution_config": req.ExecutionConfig, "comparison_releases": req.ComparisonReleases}
	result := object{"state": "planned", "manifest": manifest, "created_at": time.Now().UTC().Format(time.RFC3339)}
	if err := json.NewEncoder(f).Encode(result); err != nil {
		f.Close()
		problem(w, 500, "request could not be stored")
		return
	}
	if err := f.Close(); err != nil {
		problem(w, 500, "request could not be stored")
		return
	}
	if err := os.Link(f.Name(), path); os.IsExist(err) {
		problem(w, 409, "run ID already exists")
		return
	} else if err != nil {
		problem(w, 500, "request could not be stored")
		return
	}
	send(w, http.StatusCreated, result)
}
