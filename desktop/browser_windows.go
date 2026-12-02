//go:build windows

package main

import (
	"fmt"
	"syscall"
	"unsafe"
)

func openBrowser(url string) error {
	verb, err := syscall.UTF16PtrFromString("open")
	if err != nil {
		return err
	}
	target, err := syscall.UTF16PtrFromString(url)
	if err != nil {
		return err
	}
	procedure := syscall.NewLazyDLL("shell32.dll").NewProc("ShellExecuteW")
	result, _, _ := procedure.Call(0, uintptr(unsafe.Pointer(verb)), uintptr(unsafe.Pointer(target)), 0, 0, 1)
	if result <= 32 {
		return fmt.Errorf("Windows could not open your default browser (code %d)", result)
	}
	return nil
}
