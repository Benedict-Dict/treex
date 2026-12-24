package main

import (
	_ "embed"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"syscall"
	"unsafe"
)

//go:embed payload.zip
var payload []byte

func lockLauncher(cache string) (syscall.Handle, error) {
	path, err := syscall.UTF16PtrFromString(filepath.Join(cache, "launcher.lock"))
	if err != nil {
		return syscall.InvalidHandle, err
	}
	// The backend inherits the exclusive handle so it remains protected if the launcher exits early.
	attrs := syscall.SecurityAttributes{InheritHandle: 1}
	attrs.Length = uint32(unsafe.Sizeof(attrs))
	handle, err := syscall.CreateFile(path, syscall.GENERIC_READ|syscall.GENERIC_WRITE, 0,
		&attrs, syscall.OPEN_ALWAYS, syscall.FILE_FLAG_OPEN_REPARSE_POINT, 0)
	const sharingViolation syscall.Errno = 32
	if errors.Is(err, sharingViolation) {
		return syscall.InvalidHandle, errors.New("Treex is already using this data folder.")
	}
	return handle, err
}

func run() error {
	exe, err := os.Executable()
	if err != nil {
		return err
	}
	data := filepath.Join(filepath.Dir(exe), "Treex Data")
	cache := filepath.Join(data, ".runtime")
	if err := os.MkdirAll(cache, 0700); err != nil {
		return err
	}
	info, err := os.Lstat(cache)
	if err != nil {
		return err
	}
	if !info.IsDir() || info.Mode()&os.ModeSymlink != 0 {
		return fmt.Errorf("invalid runtime directory: %s", cache)
	}
	lock, err := lockLauncher(cache)
	if err != nil {
		return fmt.Errorf("lock runtime: %w", err)
	}
	defer syscall.CloseHandle(lock)
	return runSession(cache, data, payload, func(root, data string) error {
		return runWindow(root, data, &syscall.SysProcAttr{
			HideWindow: true, CreationFlags: 0x08000000,
			AdditionalInheritedHandles: []syscall.Handle{lock},
		})
	})
}

func main() {
	if !runtimeAvailable() {
		return
	}
	if err := run(); err != nil {
		showError(launchMessage(err))
		os.Exit(1)
	}
}
