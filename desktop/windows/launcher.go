package main

import (
	"archive/zip"
	"bytes"
	"errors"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"strings"
	"time"
)

func unpack(destination string, payload []byte) error {
	archive, err := zip.NewReader(bytes.NewReader(payload), int64(len(payload)))
	if err != nil {
		return err
	}
	for _, member := range archive.File {
		name := filepath.FromSlash(member.Name)
		if !filepath.IsLocal(name) {
			return fmt.Errorf("invalid runtime path: %s", member.Name)
		}
		path := filepath.Join(destination, name)
		if member.FileInfo().IsDir() {
			if err := os.MkdirAll(path, 0700); err != nil {
				return err
			}
			continue
		}
		if !member.Mode().IsRegular() {
			return fmt.Errorf("invalid runtime file: %s", member.Name)
		}
		if err := os.MkdirAll(filepath.Dir(path), 0700); err != nil {
			return err
		}
		if err := unpackFile(member, path); err != nil {
			return err
		}
	}
	return nil
}

func unpackFile(member *zip.File, path string) error {
	source, err := member.Open()
	if err != nil {
		return err
	}
	defer source.Close()
	target, err := os.OpenFile(path, os.O_WRONLY|os.O_CREATE|os.O_EXCL, 0600)
	if err != nil {
		return err
	}
	_, err = io.Copy(target, source)
	return errors.Join(err, target.Close())
}

const sessionMarker = ".treex-session"

// The launcher holds its lock while it cleans up, so a new launch fails until this ends.
const cleanupTimeout = 3 * time.Second

func removeSession(dir string) error {
	// Remove the marker last so a busy runtime file can be retried on the next launch.
	if err := os.RemoveAll(filepath.Join(dir, "files")); err != nil {
		return err
	}
	if err := os.Remove(filepath.Join(dir, sessionMarker)); err != nil && !os.IsNotExist(err) {
		return err
	}
	return os.Remove(dir)
}

func cleanPrevious(cache string) {
	entries, err := os.ReadDir(cache)
	if err != nil {
		fmt.Fprintln(os.Stderr, err)
		return
	}
	for _, entry := range entries {
		name := entry.Name()
		if !strings.HasPrefix(name, "treex-") || !entry.IsDir() || entry.Type()&os.ModeSymlink != 0 {
			continue
		}
		dir := filepath.Join(cache, name)
		marker := filepath.Join(dir, sessionMarker)
		info, err := os.Lstat(marker)
		if err != nil || !info.Mode().IsRegular() || info.Size() != int64(len(name)) {
			continue
		}
		owner, err := os.ReadFile(marker)
		if err == nil && string(owner) == name {
			if err := removeSession(dir); err != nil {
				fmt.Fprintln(os.Stderr, err)
			}
		}
	}
}

func runSession(cache, data string, payload []byte, launch func(string, string) error) error {
	cleanPrevious(cache)
	dir, err := os.MkdirTemp(cache, "treex-")
	if err != nil {
		return err
	}
	if err := os.WriteFile(filepath.Join(dir, sessionMarker), []byte(filepath.Base(dir)), 0600); err != nil {
		return errors.Join(err, os.Remove(dir))
	}
	defer func() {
		// Windows can keep the DLLs of the finished backend busy for a moment.
		err := removeSession(dir)
		for deadline := time.Now().Add(cleanupTimeout); err != nil && time.Now().Before(deadline); {
			time.Sleep(100 * time.Millisecond)
			err = removeSession(dir)
		}
		if err != nil {
			fmt.Fprintln(os.Stderr, err)
		}
	}()
	runtime := filepath.Join(dir, "files")
	if err := unpack(runtime, payload); err != nil {
		return fmt.Errorf("unpack runtime: %w", err)
	}
	return launch(runtime, data)
}

type windowSize struct {
	Width  int32 `json:"width"`
	Height int32 `json:"height"`
}

// Windows measures the window in physical pixels, so the sizes grow with the display scale.
const baseDPI = 96

func scaledSize(width, height, dpi int32) windowSize {
	if dpi <= 0 {
		dpi = baseDPI
	}
	return windowSize{width * dpi / baseDPI, height * dpi / baseDPI}
}

func minimumSize(dpi int32) windowSize { return scaledSize(800, 540, dpi) }

func fitSize(size windowSize, workWidth, workHeight int32) windowSize {
	if workWidth > 0 {
		size.Width = min(size.Width, workWidth)
	}
	if workHeight > 0 {
		size.Height = min(size.Height, workHeight)
	}
	return size
}

func initialSize(saved windowSize, dpi, workWidth, workHeight int32) windowSize {
	least := fitSize(minimumSize(dpi), workWidth, workHeight)
	if saved.Width < least.Width || saved.Width > 16384 || saved.Height < least.Height || saved.Height > 16384 {
		saved = scaledSize(1240, 800, dpi)
	}
	return fitSize(saved, workWidth, workHeight)
}

const maxLogBytes = 4096

func launchMessage(err error) string {
	return "Unable to start Treex.\n\n" + strings.ReplaceAll(err.Error(), "\x00", "�")
}

func logTail(file *os.File) (string, error) {
	info, err := file.Stat()
	if err != nil {
		return "", err
	}
	offset := info.Size() - maxLogBytes
	prefix := ""
	if offset > 0 {
		prefix = "…\n"
	} else {
		offset = 0
	}
	tail := make([]byte, maxLogBytes)
	n, err := file.ReadAt(tail, offset)
	if err != nil && err != io.EOF {
		return "", err
	}
	return prefix + strings.ToValidUTF8(string(bytes.TrimSpace(tail[:n])), "�"), nil
}
