package main

// #include <stdlib.h>
import "C"

//export StartBridge
func StartBridge(path *C.char) *C.char {
	u, e := serve(C.GoString(path))
	if e != nil {
		return nil
	}
	return C.CString(u)
}
func main() {}
