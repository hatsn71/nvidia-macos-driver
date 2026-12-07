#!/usr/bin/env python3
"""On NVIDIA the plugin opens the NVK beside its own image (the fork's single-bundle layout) and otherwise the package's NVK in
/Library/GPUBundles/nvmtl, where the NullMoth package installs it. Without the fallback a plugin installed into a package
bundle opened no Vulkan driver, refused the Metal device, and WindowServer stopped on a CoreDisplay assertion at every start.
Runs the path choice for real: the static functions are lifted out of plugin/nvmtl_vk.c into a small C program, and a fake
bundle and package folder decide what exists. A negative control without the fallback must fail the same cases.
usage: test_nvk_icd_fallback.py [repo root]"""
import os, pathlib, re, subprocess, sys, tempfile

root = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else pathlib.Path(__file__).resolve().parents[1])
src = (root / 'plugin/nvmtl_vk.c').read_text()
icd_h = root / 'plugin/nvmtl_bundled_icd.h'

def lift(text):
    a = text.index('static const char *nvmtl_icd_lib_path(void);')
    b = text.index('#define NVMTL_ICD_LIB nvmtl_icd_lib_path()')
    return text[a:b]

HARNESS = r'''
#include <dlfcn.h>
#include <limits.h>
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include "%(icd)s"
static int nvmtl_code_path_allowed(const char *p) { return p && p[0] == '/'; }
static unsigned short nvmtl_vk_vendor(void) { return 0x10de; }
#define NVMTL_PACKAGE_NVIDIA_ICD PACKAGE_ICD
%(body)s
int main(void) { const char *p = nvmtl_icd_lib_path(); printf("%%s\n", p ? p : "(none)"); return 0; }
'''

def build(body, package_icd, tmp, name):
    body = re.sub(r'#define NVMTL_PACKAGE_NVIDIA_ICD[^\n]*\n', '', body)
    c = pathlib.Path(tmp) / (name + '.c')
    c.write_text(HARNESS % {'icd': icd_h, 'body': body})
    exe = pathlib.Path(tmp) / name
    r = subprocess.run(['cc', '-w', '-DPACKAGE_ICD="%s"' % package_icd, str(c), '-o', str(exe)], capture_output=True, text=True)
    if r.returncode:
        print(r.stderr[:2000]); sys.exit(2)
    return exe

def run(exe, sibling, env_icd=None):
    # the executable stands in for the plugin image: its folder is the bundle's MacOS folder
    sib = exe.parent / 'libvulkan_nouveau.dylib'
    if sibling: sib.write_bytes(b'nvk')
    elif sib.exists(): sib.unlink()
    env = dict(os.environ); env.pop('NVMTL_ICD_LIB', None)
    if env_icd: env['NVMTL_ICD_LIB'] = env_icd
    return subprocess.run([str(exe)], capture_output=True, text=True, env=env).stdout.strip()

fails = 0
def check(name, ok):
    global fails
    print(('ok   ' if ok else 'FAIL ') + name); fails += 0 if ok else 1

with tempfile.TemporaryDirectory() as t:
    pkg = pathlib.Path(t) / 'GPUBundles/nvmtl'; pkg.mkdir(parents=True)
    pkg_icd = pkg / 'libvulkan_nouveau.dylib'; pkg_icd.write_bytes(b'nvk')
    bundle = pathlib.Path(t) / 'bundle'; bundle.mkdir()
    exe = build(lift(src), str(pkg_icd), str(bundle), 'plugin')
    real_pkg = os.path.realpath(pkg_icd)
    check('an NVK beside the plugin is the one opened', run(exe, True) == os.path.realpath(bundle / 'libvulkan_nouveau.dylib'))
    check('no NVK beside the plugin: the package NVK in GPUBundles/nvmtl is opened', run(exe, False) == real_pkg)
    pkg_icd.unlink()
    check('neither present: no driver path at all', run(exe, False) == '(none)')
    pkg_icd.write_bytes(b'nvk')
    other = pathlib.Path(t) / 'other.dylib'; other.write_bytes(b'x')
    check('an allowed NVMTL_ICD_LIB override still wins', run(exe, False, str(other)) == os.path.realpath(other))
    # negative control: the single-bundle-only choice this fallback replaced
    old = lift(src)
    old = old[:old.index('    g_nvidia_icd_path[0] = 0;')] + '}\n' + old[old.index('static const char *nvmtl_icd_lib_path(void) {'):]
    ctrl = build(old, str(pkg_icd), str(bundle), 'control')
    check('negative control: without the fallback the package layout opens nothing', run(ctrl, False) == '(none)')

print(f'{fails} failed' if fails else 'all passed'); sys.exit(1 if fails else 0)
