#!/bin/bash

set -e
cd "$(dirname "$0")"
git pull

cd MMOCoreORB
make -j8

cd bin
exec ./core3
