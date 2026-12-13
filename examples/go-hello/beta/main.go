package main

import (
	"fmt"
	"time"
)

const name = "beta"

func main() {
	ticker := time.NewTicker(time.Second)
	defer ticker.Stop()

	// Set a breakpoint on the Println line to inspect count while debugging
	for count := 1; ; count++ {
		<-ticker.C
		// beta prints its own timestamp, alpha does not
		fmt.Println(time.Now().Format("2006-01-02 15:04:05"), "hello from", name, "#", count)
	}
}
