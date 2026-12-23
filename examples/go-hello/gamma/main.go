package main

import (
	"fmt"
	"strings"
	"time"
)

const name = "gamma"

const (
	green  = "\x1b[32m"
	yellow = "\x1b[33m"
	red    = "\x1b[31m"
	cyan   = "\x1b[36m"
	reset  = "\x1b[0m"
)

// banner is wider than 80 columns, like a web framework's startup box, so it breaks when
// All output wraps at the wrong width
func banner() {
	const width = 96
	line := strings.Repeat("─", width)
	fmt.Println(cyan + "┌" + line + "┐" + reset)
	fmt.Printf("%s│%s%s│%s\n", cyan, center("GAMMA  v1.0.0", width), cyan, reset)
	fmt.Printf("%s│%s%s│%s\n", cyan, center("http://127.0.0.1:8080  ·  handlers: 12  ·  pid: 4242", width), cyan, reset)
	fmt.Println(cyan + "└" + line + "┘" + reset)
}

func center(text string, width int) string {
	pad := width - len([]rune(text))
	left := pad / 2
	return strings.Repeat(" ", left) + text + strings.Repeat(" ", pad-left)
}

// routes prints a table of several lines at once
func routes() {
	fmt.Println("+--------+-----------------+----------+")
	fmt.Println("| METHOD | PATH            | STATUS   |")
	fmt.Println("+--------+-----------------+----------+")
	fmt.Println("| GET    | /health         | " + green + "200 OK  " + reset + " |")
	fmt.Println("| POST   | /orders         | " + yellow + "202 WAIT" + reset + " |")
	fmt.Println("| GET    | /orders/{id}    | " + red + "404 MISS" + reset + " |")
	fmt.Println("+--------+-----------------+----------+")
}

func main() {
	banner()
	ticker := time.NewTicker(time.Second)
	defer ticker.Stop()

	levels := []struct{ color, name string }{{green, "INFO"}, {yellow, "WARN"}, {red, "ERROR"}}

	// Set a breakpoint on the Printf line to inspect count while debugging
	for count := 1; ; count++ {
		<-ticker.C
		level := levels[count%len(levels)]
		// key=value logs with a colored level, unlike alpha and beta
		fmt.Printf("%slevel=%s%s service=%s seq=%d latency_ms=%d\n",
			level.color, level.name, reset, name, count, 10+count*7%50)
		if count%3 == 0 {
			// a long line, much wider than the pane, to see wrapping and H-scroll at work
			fmt.Printf("%slevel=%s%s service=%s seq=%d msg=%q payload=%s\n", level.color, level.name,
				reset, name, count, "request body too large, rejected after reading it in chunks",
				strings.Repeat("0123456789abcdef", 20))
		}
		if count%5 == 0 {
			routes()
		}
	}
}
