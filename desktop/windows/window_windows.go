package main

import (
	"bufio"
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"strconv"
	"strings"
	"syscall"
	"unsafe"

	"github.com/wailsapp/go-webview2/pkg/edge"
	"github.com/wailsapp/go-webview2/webviewloader"
	"golang.org/x/sys/windows"
)

const home = "https://treex.invalid/"
const wmReply = 0x8001
const wmProcessFailed = 0x8002
const wmClose = 0x0010

var user32 = windows.NewLazySystemDLL("user32.dll")

func wide(text string) *uint16 { return windows.StringToUTF16Ptr(text) }

func showError(text string) {
	user32.NewProc("MessageBoxW").Call(0, uintptr(unsafe.Pointer(wide(text))), uintptr(unsafe.Pointer(wide("Treex"))), 0x10)
}

func runtimeAvailable() bool {
	version, err := webviewloader.GetAvailableCoreWebView2BrowserVersionString("")
	if err == nil && version != "" {
		return true
	}
	prompt := wide("Treex requires Microsoft Edge WebView2 Runtime. Open the Microsoft download page?")
	answer, _, _ := user32.NewProc("MessageBoxW").Call(0, uintptr(unsafe.Pointer(prompt)), uintptr(unsafe.Pointer(wide("Treex"))), 0x34)
	if answer == 6 {
		windows.ShellExecute(0, wide("open"), wide("https://developer.microsoft.com/microsoft-edge/webview2/"), nil, nil, 1)
	}
	return false
}

type windowClass struct {
	size, style                        uint32
	proc                               uintptr
	classExtra, windowExtra            int32
	instance, icon, cursor, background uintptr
	menu, name                         *uint16
	smallIcon                          uintptr
}

type asset struct{ File, Mime string }

func loadAssets(view *edge.Chromium, folder string) error {
	manifest, err := os.ReadFile(filepath.Join(folder, "manifest.json"))
	if err != nil {
		return err
	}
	var files map[string]asset
	if err = json.Unmarshal(manifest, &files); err != nil {
		return err
	}
	content := make(map[string][]byte)
	for route, file := range files {
		if !filepath.IsLocal(file.File) {
			return errors.New("invalid resource path")
		}
		content[route], err = os.ReadFile(filepath.Join(folder, file.File))
		if err != nil {
			return err
		}
	}
	// The host is virtual. Only manifest entries are served, including module imports.
	view.WebResourceRequestedCallback = func(req *edge.ICoreWebView2WebResourceRequest, args *edge.ICoreWebView2WebResourceRequestedEventArgs) {
		uri, _ := req.GetUri()
		method, _ := req.GetMethod()
		status, reason, headers := 403, "Forbidden", ""
		var body []byte
		if strings.HasPrefix(uri, home) && method == "GET" {
			route := uri[len(home)-1:]
			if file, ok := files[route]; ok {
				body, status, reason = content[route], 200, "OK"
				headers = "Content-Type: " + file.Mime + "; charset=utf-8\r\nCache-Control: no-store\r\nContent-Security-Policy: default-src 'self'; connect-src 'none'; frame-src 'none'; object-src 'none'"
			}
		}
		// go-webview2 v1.0.23 drops the body passed here, so it is attached separately.
		response, err := view.Environment().CreateWebResourceResponse(nil, status, reason, headers)
		if err != nil {
			return
		}
		defer response.Release()
		if len(body) > 0 && response.PutByteContent(body) != nil {
			return
		}
		args.PutResponse(response)
	}
	view.AddWebResourceRequestedFilter("*", edge.COREWEBVIEW2_WEB_RESOURCE_CONTEXT_ALL)
	return nil
}

type rectangle struct{ left, top, right, bottom int32 }

func (r rectangle) size() windowSize { return windowSize{r.right - r.left, r.bottom - r.top} }

type windowPlacement struct {
	length, flags, show  uint32
	minimized, maximized [2]int32
	normal               rectangle
}

func windowDPI(hwnd uintptr) int32 {
	dpi, _, _ := user32.NewProc("GetDpiForWindow").Call(hwnd)
	return int32(dpi)
}

func workArea(hwnd uintptr) rectangle {
	var info struct {
		size          uint32
		monitor, work rectangle
		flags         uint32
	}
	info.size = uint32(unsafe.Sizeof(info))
	monitor, _, _ := user32.NewProc("MonitorFromWindow").Call(hwnd, 2)
	user32.NewProc("GetMonitorInfoW").Call(monitor, uintptr(unsafe.Pointer(&info)))
	return info.work
}

func moveWindow(hwnd uintptr, left, top int32, size windowSize) {
	const noZOrderNoActivate = 0x0014
	user32.NewProc("SetWindowPos").Call(hwnd, 0, uintptr(left), uintptr(top), uintptr(size.Width), uintptr(size.Height), noZOrderNoActivate)
}

// The display scale is known only once Windows has placed the window on a monitor.
func restoreSize(hwnd uintptr, folder string) {
	var saved windowSize
	raw, _ := os.ReadFile(filepath.Join(folder, "window.json"))
	if json.Unmarshal(raw, &saved) != nil {
		saved = windowSize{}
	}
	var rect rectangle
	user32.NewProc("GetWindowRect").Call(hwnd, uintptr(unsafe.Pointer(&rect)))
	work := workArea(hwnd)
	area := work.size()
	size := initialSize(saved, windowDPI(hwnd), area.Width, area.Height)
	if area.Width > 0 && area.Height > 0 {
		rect.left = max(work.left, min(rect.left, work.right-size.Width))
		rect.top = max(work.top, min(rect.top, work.bottom-size.Height))
	}
	moveWindow(hwnd, rect.left, rect.top, size)
}

func saveSize(hwnd uintptr, folder string) {
	// A maximized or minimized window keeps the size it returns to.
	var placement windowPlacement
	placement.length = uint32(unsafe.Sizeof(placement))
	if ok, _, _ := user32.NewProc("GetWindowPlacement").Call(hwnd, uintptr(unsafe.Pointer(&placement))); ok == 0 {
		return
	}
	size := placement.normal.size()
	file, err := os.CreateTemp(folder, ".window-*")
	if err != nil {
		return
	}
	defer os.Remove(file.Name())
	err = json.NewEncoder(file).Encode(size)
	if file.Close() == nil && err == nil {
		os.Rename(file.Name(), filepath.Join(folder, "window.json"))
	}
}

type packet struct {
	ID      uint64
	Request map[string]json.RawMessage
}

func runWindow(root, data string, attrs *syscall.SysProcAttr) error {
	view := edge.NewChromium()
	view.DataPath = filepath.Join(data, ".runtime", "WebView2")
	view.SetErrorCallback(func(err error) {
		// go-webview2 exits right after most errors and waits forever after a failed start.
		showError(launchMessage(err))
		os.Exit(1)
	})
	ready := false
	replies := make(chan string, 64)
	requests := make(chan packet, 256)
	stop := make(chan struct{})
	proc := syscall.NewCallback(func(hwnd, msg, wp, lp uintptr) uintptr {
		switch msg {
		case wmClose:
			if ready {
				saveSize(hwnd, data)
			}
		case 2: // WM_DESTROY
			ready = false
			view.ShuttingDown()
			user32.NewProc("PostQuitMessage").Call(0)
			return 0
		case 5: // WM_SIZE
			if ready {
				view.Resize()
			}
		case 7: // WM_SETFOCUS
			if ready {
				view.Focus()
			}
		case 0x0024: // WM_GETMINMAXINFO
			limits := *(**struct{ reserved, maxSize, maxPosition, minTrack, maxTrack [2]int32 })(unsafe.Pointer(&lp))
			area := workArea(hwnd).size()
			least := fitSize(minimumSize(windowDPI(hwnd)), area.Width, area.Height)
			limits.minTrack = [2]int32{least.Width, least.Height}
			return 0
		case 0x02e0: // WM_DPICHANGED
			suggested := **(**rectangle)(unsafe.Pointer(&lp))
			moveWindow(hwnd, suggested.left, suggested.top, suggested.size())
			return 0
		case wmReply:
			select {
			case script := <-replies:
				if ready {
					view.Eval(script)
				}
			default:
			}
			return 0
		case wmProcessFailed:
			if !ready {
				return 0
			}
			if wp == edge.COREWEBVIEW2_PROCESS_FAILED_KIND_RENDER_PROCESS_EXITED {
				view.Navigate(home)
				return 0
			}
			// The view cannot be used after its browser process has ended.
			saveSize(hwnd, data)
			ready = false
			showError("The Microsoft Edge WebView2 process stopped unexpectedly. Start Treex again.")
			user32.NewProc("PostMessageW").Call(hwnd, wmClose, 0, 0)
			return 0
		}
		result, _, _ := user32.NewProc("DefWindowProcW").Call(hwnd, msg, wp, lp)
		return result
	})
	instance, _, _ := windows.NewLazySystemDLL("kernel32.dll").NewProc("GetModuleHandleW").Call(0)
	icon, _, _ := user32.NewProc("LoadIconW").Call(instance, 1)
	cursor, _, _ := user32.NewProc("LoadCursorW").Call(0, 32512)
	class := windowClass{proc: proc, instance: instance, icon: icon, cursor: cursor, name: wide("Treex")}
	class.size = uint32(unsafe.Sizeof(class))
	atom, _, err := user32.NewProc("RegisterClassExW").Call(uintptr(unsafe.Pointer(&class)))
	if atom == 0 {
		return err
	}
	hwnd, _, err := user32.NewProc("CreateWindowExW").Call(0, atom, uintptr(unsafe.Pointer(class.name)), 0x00cf0000, 0x80000000, 0x80000000, 1240, 800, 0, 0, instance, 0)
	if hwnd == 0 {
		return err
	}
	restoreSize(hwnd, data)
	if !view.Embed(hwnd) {
		return errors.New("WebView2 initialization failed")
	}
	if err := loadAssets(view, filepath.Join(root, "web")); err != nil {
		return err
	}
	settings, err := view.GetSettings()
	if err != nil {
		return err
	}
	settings.PutAreDevToolsEnabled(false)
	settings.PutAreDefaultContextMenusEnabled(false)
	settings.PutAreBrowserAcceleratorKeysEnabled(false)
	view.AllowExternalDrag(false)
	view.MessageCallback = func(msg string, sender *edge.ICoreWebView2, args *edge.ICoreWebView2WebMessageReceivedEventArgs) {
		source, err := args.GetSource()
		var p packet
		if err != nil || source != home || json.Unmarshal([]byte(msg), &p) != nil || p.ID == 0 || p.Request == nil {
			return
		}
		p.Request["id"] = json.RawMessage(strconv.FormatUint(p.ID, 10))
		select {
		case requests <- p:
		default:
			view.Eval(fmt.Sprintf("window.treexReply?.(%d,{status:503,payload:{}})", p.ID))
		}
	}

	view.ProcessFailedCallback = func(_ *edge.ICoreWebView2, args *edge.ICoreWebView2ProcessFailedEventArgs) {
		kind, err := args.GetProcessFailedKind()
		if err == nil && kind <= edge.COREWEBVIEW2_PROCESS_FAILED_KIND_RENDER_PROCESS_EXITED {
			user32.NewProc("PostMessageW").Call(hwnd, wmProcessFailed, uintptr(kind), 0)
		}
	}

	logFile, err := os.OpenFile(filepath.Join(root, "backend.log"), os.O_CREATE|os.O_EXCL|os.O_RDWR, 0600)
	if err != nil {
		return err
	}
	defer logFile.Close()
	cmd := exec.Command(filepath.Join(root, "python.exe"), "-B", "-X", "utf8", filepath.Join(root, "backend.py"), "--data-dir", data)
	cmd.Dir, cmd.Stderr, cmd.SysProcAttr = root, logFile, attrs
	input, err := cmd.StdinPipe()
	if err != nil {
		return err
	}
	output, err := cmd.StdoutPipe()
	if err != nil {
		return err
	}
	if err = cmd.Start(); err != nil {
		return err
	}
	post := user32.NewProc("PostMessageW")
	go func() {
		defer input.Close()
		for p := range requests {
			request, err := json.Marshal(p.Request)
			if err != nil {
				continue
			}
			if _, err := input.Write(append(request, '\n')); err != nil {
				return
			}
		}
	}()
	done := make(chan error, 1)
	go func() {
		reader := bufio.NewReader(output)
		for {
			line, err := reader.ReadBytes('\n')
			if err != nil {
				break
			}
			var reply struct{ ID uint64 }
			if json.Unmarshal(line, &reply) != nil || reply.ID == 0 {
				continue
			}
			script := fmt.Sprintf("if(location.href===%q)window.treexReply?.(%d,%s)", home, reply.ID, line)
			select {
			case replies <- script:
				post.Call(hwnd, wmReply, 0, 0)
			case <-stop:
			}
		}
		done <- cmd.Wait()
		post.Call(hwnd, wmClose, 0, 0)
	}()
	ready = true
	view.Resize()
	view.Navigate(home)
	user32.NewProc("ShowWindow").Call(hwnd, 1)
	// The controller was created for a hidden window and stays hidden until told otherwise.
	if err := view.Show(); err != nil {
		return err
	}
	var message [48]byte
	for {
		result, _, _ := user32.NewProc("GetMessageW").Call(uintptr(unsafe.Pointer(&message)), 0, 0, 0)
		if int32(result) <= 0 {
			break
		}
		user32.NewProc("TranslateMessage").Call(uintptr(unsafe.Pointer(&message)))
		user32.NewProc("DispatchMessageW").Call(uintptr(unsafe.Pointer(&message)))
	}
	close(requests)
	close(stop)
	if err := <-done; err != nil {
		tail, readErr := logTail(logFile)
		return errors.Join(fmt.Errorf("%w\n%s", err, tail), readErr)
	}
	return nil
}
