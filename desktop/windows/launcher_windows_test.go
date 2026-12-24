package main

import (
	"os"
	"os/exec"
	"syscall"
	"testing"
)

func TestLauncherLock(t *testing.T) {
	cache := t.TempDir()
	handle, err := lockLauncher(cache)
	if err != nil {
		t.Fatal(err)
	}
	if second, err := lockLauncher(cache); err == nil {
		syscall.CloseHandle(second)
		syscall.CloseHandle(handle)
		t.Fatal("second launcher acquired the lock")
	}

	// Keep a child alive while the parent gives up its own handle.
	child := exec.Command(os.Args[0], "-test.run=^TestLockChild$")
	child.Env = append(os.Environ(), "TREEX_LOCK_TEST_CHILD=1")
	child.SysProcAttr = &syscall.SysProcAttr{AdditionalInheritedHandles: []syscall.Handle{handle}}
	input, err := child.StdinPipe()
	if err != nil {
		t.Fatal(err)
	}
	err = child.Start()
	syscall.CloseHandle(handle)
	if err != nil {
		t.Fatal(err)
	}
	if second, err := lockLauncher(cache); err == nil {
		syscall.CloseHandle(second)
		t.Error("child did not keep the lock")
	}
	input.Close()
	if err := child.Wait(); err != nil {
		t.Fatal(err)
	}
	next, err := lockLauncher(cache)
	if err != nil {
		t.Fatal(err)
	}
	syscall.CloseHandle(next)
}

func TestLockChild(t *testing.T) {
	if os.Getenv("TREEX_LOCK_TEST_CHILD") == "1" {
		var b [1]byte
		os.Stdin.Read(b[:])
	}
}
