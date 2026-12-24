package main

import (
	"archive/zip"
	"bytes"
	"errors"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
	"unicode/utf8"
)

func testArchive(t *testing.T, names ...string) []byte {
	t.Helper()
	var buf bytes.Buffer
	w := zip.NewWriter(&buf)
	for _, name := range names {
		f, err := w.Create(name)
		if err != nil {
			t.Fatal(err)
		}
		if _, err := f.Write([]byte("sample")); err != nil {
			t.Fatal(err)
		}
	}
	if err := w.Close(); err != nil {
		t.Fatal(err)
	}
	return buf.Bytes()
}

func TestUnpack(t *testing.T) {
	dir := t.TempDir()
	payload := testArchive(t, "web/app.js")
	if err := unpack(dir, payload); err != nil {
		t.Fatal(err)
	}
	if got, err := os.ReadFile(filepath.Join(dir, "web", "app.js")); err != nil || string(got) != "sample" {
		t.Fatalf("extracted %q: %v", got, err)
	}
	if err := unpack(dir, payload); err == nil {
		t.Fatal("existing file overwritten")
	}
}

func TestFailedSessionCleansPartialExtraction(t *testing.T) {
	cache := t.TempDir()
	missingInterpreter := func(root, _ string) error {
		_, err := os.Stat(filepath.Join(root, "python.exe"))
		return err
	}
	for _, payload := range [][]byte{[]byte("invalid zip"), testArchive(t, "web/app.js", "../../outside"), testArchive(t, "web/app.js")} {
		if err := runSession(cache, t.TempDir(), payload, missingInterpreter); err == nil {
			t.Fatal("expected invalid archive, invalid path or missing interpreter to fail")
		}
		if entries, err := os.ReadDir(cache); err != nil || len(entries) != 0 {
			t.Fatalf("session left files: %v, %v", entries, err)
		}
	}
}

func TestSessionCleanupWaitsForBusyFile(t *testing.T) {
	cache := t.TempDir()
	released := make(chan error, 1)
	err := runSession(cache, t.TempDir(), testArchive(t, "web/app.js"), func(root, _ string) error {
		// An open file blocks removal on Windows, a read-only folder does on other systems.
		web := filepath.Join(root, "web")
		file, err := os.Open(filepath.Join(web, "app.js"))
		if err != nil {
			return err
		}
		if err := os.Chmod(web, 0500); err != nil {
			return errors.Join(err, file.Close())
		}
		blocked := os.Remove(filepath.Join(web, "app.js")) != nil
		time.AfterFunc(500*time.Millisecond, func() {
			released <- errors.Join(os.Chmod(web, 0700), file.Close())
		})
		if !blocked {
			return errors.New("the test file is not busy")
		}
		return nil
	})
	if err := errors.Join(err, <-released); err != nil {
		t.Fatal(err)
	}
	if entries, err := os.ReadDir(cache); err != nil || len(entries) != 0 {
		t.Fatalf("session left files: %v, %v", entries, err)
	}
}

func TestCleanupRequiresMatchingMarker(t *testing.T) {
	cache := t.TempDir()
	for name, owner := range map[string]string{
		"treex-old": "treex-old", "treex-legacy": "", "treex-other": "treex-wrong", "unrelated": "unrelated",
	} {
		dir := filepath.Join(cache, name)
		if err := os.MkdirAll(filepath.Join(dir, "files"), 0700); err != nil {
			t.Fatal(err)
		}
		if owner != "" {
			if err := os.WriteFile(filepath.Join(dir, sessionMarker), []byte(owner), 0600); err != nil {
				t.Fatal(err)
			}
		}
	}
	cleanPrevious(cache)
	if _, err := os.Stat(filepath.Join(cache, "treex-old")); !os.IsNotExist(err) {
		t.Fatalf("orphan was not removed: %v", err)
	}
	for _, name := range []string{"treex-legacy", "treex-other", "unrelated"} {
		if _, err := os.Stat(filepath.Join(cache, name, "files")); err != nil {
			t.Fatal(err)
		}
	}
}

func TestDialogText(t *testing.T) {
	got := launchMessage(errors.New("failed\x00detail"))
	if strings.ContainsRune(got, 0) || !strings.HasSuffix(got, "detail") {
		t.Fatalf("unusable Windows dialog text: %q", got)
	}
}

func TestLogTail(t *testing.T) {
	file, err := os.CreateTemp(t.TempDir(), "backend")
	if err != nil {
		t.Fatal(err)
	}
	defer file.Close()
	for _, line := range []string{"", " error ", strings.Repeat("é", maxLogBytes) + " last"} {
		if _, err := file.WriteString(line); err != nil {
			t.Fatal(err)
		}
		got, err := logTail(file)
		if err != nil {
			t.Fatal(err)
		}
		if len(line) <= maxLogBytes {
			if got != strings.TrimSpace(line) {
				t.Fatalf("unexpected log %q", got)
			}
		} else if len(got) > maxLogBytes+8 || !utf8.ValidString(got) || !strings.HasSuffix(got, "last") {
			t.Fatalf("invalid tail of length %d", len(got))
		}
	}
}

func TestCleanupSkipsLinkedSession(t *testing.T) {
	cache, other := t.TempDir(), t.TempDir()
	name := "treex-linked"
	if err := os.Mkdir(filepath.Join(other, "files"), 0700); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(other, sessionMarker), []byte(name), 0600); err != nil {
		t.Fatal(err)
	}
	if err := os.Symlink(other, filepath.Join(cache, name)); err != nil {
		t.Skipf("symlinks unavailable: %v", err)
	}
	cleanPrevious(cache)
	if _, err := os.Stat(filepath.Join(other, "files")); err != nil {
		t.Fatal(err)
	}
}

func TestInitialSize(t *testing.T) {
	for _, test := range []struct {
		name         string
		saved        windowSize
		dpi          int32
		workW, workH int32
		want         windowSize
	}{
		{"default", windowSize{}, 96, 1920, 1040, windowSize{1240, 800}},
		{"default at 200%", windowSize{}, 192, 3840, 2080, windowSize{2480, 1600}},
		{"default does not exceed the screen", windowSize{}, 144, 1920, 1040, windowSize{1860, 1040}},
		{"saved", windowSize{1000, 700}, 96, 1920, 1040, windowSize{1000, 700}},
		{"saved without scaling", windowSize{1240, 800}, 192, 3840, 2080, windowSize{2480, 1600}},
		{"saved on a larger screen", windowSize{3000, 1900}, 96, 1920, 1040, windowSize{1920, 1040}},
		{"damaged", windowSize{20000, -5}, 96, 1920, 1040, windowSize{1240, 800}},
		{"unknown scale and screen", windowSize{}, 0, 0, 0, windowSize{1240, 800}},
	} {
		if got := initialSize(test.saved, test.dpi, test.workW, test.workH); got != test.want {
			t.Errorf("%s: got %v, want %v", test.name, got, test.want)
		}
	}
	if got := minimumSize(192); got != (windowSize{1600, 1080}) {
		t.Errorf("minimum size at 200%%: %v", got)
	}
}
