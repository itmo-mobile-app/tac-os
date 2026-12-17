package main

import (
	"fmt"
	"os"

	tacticalmap "github.com/itmo-mobile-app/tac-os/app/map"
)

func main() {
	if len(os.Args) != 2 {
		fmt.Fprintln(os.Stderr, "Usage: map-asset-check METADATA.json")
		os.Exit(2)
	}
	config, err := tacticalmap.LoadConfig(os.Args[1])
	if err != nil {
		fmt.Fprintln(os.Stderr, "map-asset-check:", err)
		os.Exit(1)
	}
	fmt.Printf("Valid map asset: %s (%dx%d)\n", config.Image, config.Width, config.Height)
}
