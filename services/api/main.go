package main

import (
	_ "embed"
	"encoding/json"
	"log"
	"net/http"
	"os"
	"path/filepath"
	"strings"
	"time"
)

//go:embed openapi.json
var openAPISchema []byte

type splitCounts struct {
	Train      int `json:"train"`
	Validation int `json:"validation"`
	Test       int `json:"test"`
}

type statusResponse struct {
	Dataset           string      `json:"dataset"`
	Revision          string      `json:"revision"`
	SplitCounts       splitCounts `json:"official_split_counts"`
	SourceAcquired    bool        `json:"source_acquired"`
	ProcessedBooks    int         `json:"processed_books"`
	ApprovedQuestions int         `json:"approved_questions"`
	MeasuredRuns      int         `json:"measured_runs"`
	DataState         string      `json:"data_state"`
}

func writeJSON(w http.ResponseWriter, value any) {
	w.Header().Set("Content-Type", "application/json; charset=utf-8")
	w.Header().Set("Cache-Control", "no-store")
	if err := json.NewEncoder(w).Encode(value); err != nil {
		log.Printf("encode response: %v", err)
	}
}

func method(w http.ResponseWriter, r *http.Request, want string) bool {
	if r.Method != want {
		w.Header().Set("Allow", want)
		http.Error(w, "method not allowed", http.StatusMethodNotAllowed)
		return false
	}
	return true
}

func countJSONFiles(root string) int {
	count := 0
	_ = filepath.WalkDir(root, func(path string, entry os.DirEntry, err error) error {
		if err != nil {
			return nil
		}
		if !entry.IsDir() && strings.EqualFold(filepath.Ext(entry.Name()), ".json") && !strings.HasSuffix(entry.Name(), "-manifest.json") {
			count++
		}
		return nil
	})
	return count
}

func countRawBooks(root string) int {
	count := 0
	_ = filepath.WalkDir(root, func(path string, entry os.DirEntry, err error) error {
		if err != nil {
			return nil
		}
		if !entry.IsDir() && strings.EqualFold(filepath.Ext(entry.Name()), ".txt") {
			count++
		}
		return nil
	})
	return count
}

func newHandler(dataDir string) http.Handler {
	mux := http.NewServeMux()
	research := researchAPI{root: dataDir, readToken: os.Getenv("LITERATURE_API_READ_TOKEN"), adminToken: os.Getenv("LITERATURE_API_ADMIN_TOKEN")}
	mux.Handle("/api/v1/", research)
	mux.HandleFunc("/api/v1/openapi.json", func(w http.ResponseWriter, r *http.Request) {
		if !method(w, r, http.MethodGet) {
			return
		}
		w.Header().Set("Content-Type", "application/json; charset=utf-8")
		_, _ = w.Write(openAPISchema)
	})
	mux.HandleFunc("/healthz", func(w http.ResponseWriter, r *http.Request) {
		if !method(w, r, http.MethodGet) {
			return
		}
		writeJSON(w, map[string]string{"status": "ok"})
	})
	mux.HandleFunc("/api/v1/status", func(w http.ResponseWriter, r *http.Request) {
		if !method(w, r, http.MethodGet) {
			return
		}
		processedDir := filepath.Join(dataDir, "processed")
		books := countJSONFiles(processedDir)
		sourceAcquired := countRawBooks(filepath.Join(dataDir, "raw")) > 0
		state := "source_not_acquired"
		if sourceAcquired {
			state = "source_acquired"
		}
		if books > 0 {
			state = "processed_corpus_available"
		}
		questions, runs := research.artifactCounts()
		writeJSON(w, statusResponse{
			Dataset: "PG-19", Revision: "google-deepmind/pg19@master",
			SplitCounts:    splitCounts{Train: 28602, Validation: 50, Test: 100},
			SourceAcquired: sourceAcquired, ProcessedBooks: books,
			ApprovedQuestions: questions, MeasuredRuns: runs, DataState: state,
		})
	})
	return mux
}

func main() {
	dataDir := os.Getenv("LITERATURE_DATA_DIR")
	if dataDir == "" {
		dataDir = "./data"
	}
	address := os.Getenv("API_ADDRESS")
	if address == "" {
		address = "127.0.0.1:8080"
	}
	if !strings.HasPrefix(address, "127.0.0.1:") && !strings.HasPrefix(address, "[::1]:") {
		log.Fatal("API_ADDRESS must bind to loopback; public exposure requires an authenticated deployment")
	}
	server := &http.Server{Addr: address, Handler: newHandler(dataDir), ReadHeaderTimeout: 5 * time.Second, IdleTimeout: 60 * time.Second}
	log.Printf("local literature API listening on http://%s", address)
	log.Fatal(server.ListenAndServe())
}
