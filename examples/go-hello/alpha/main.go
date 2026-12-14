package main

import (
	"fmt"
	"time"
)

const name = "alpha"

func main() {
	ticker := time.NewTicker(time.Second)
	defer ticker.Stop()

	// Set a breakpoint on the Println line to inspect count while debugging
	for count := 1; ; count++ {
		<-ticker.C
		fmt.Println("hello from", name, "#", count)
	}
}
