#!/usr/bin/env python3
"""Install a language pack into the game folder (the working directory).

usage: install-language.py CODE NAME URL MD5 SIZE
       install-language.py CODE NAME --build FOLDER MD5 DISC

Downloads the pack from URL, checks its MD5, unpacks it (<CODE>/files/...)
into mods/languages/<CODE> in place of any earlier one, and records the
release in mods/languages/<CODE>/.release. SMS Launcher runs it through
texture-progress.py, which reports the download's progress.

With --build, the pack is a translation the launcher carries: FOLDER holds
text.po (the translation kit's text.pot filled in) and pictures/, redrawn
pictures as <archive>/<file>.svtx (b'SVTX', format, width, height, texels).
It is built from the player's own North American disc: the text with the
kit's make_translation_pack.py (in translation-kit/ beside this script), and
each picture as the disc's own .bti with its texels and size replaced. No
game files are downloaded. .release records MD5 (the launcher's, of the
folder), so a changed translation is built again.
"""
import hashlib
import json
import os
import shutil
import sys
import tempfile
import urllib.request
import zipfile


def check_code(code):
    if not code.replace('-', '').replace('_', '').isalnum():
        sys.exit('error: bad language code %r' % code)


def without_pillow():
    """The kit's tools import Pillow for drawing letters into the fonts; a
    translation whose letters the fonts have never draws, so the game's
    Python needs no Pillow for it."""
    try:
        import PIL.Image  # noqa: F401
        return
    except ImportError:
        pass
    import types
    pil = types.ModuleType('PIL')
    for part in ('Image', 'ImageChops', 'ImageDraw', 'ImageFilter'):
        mod = types.ModuleType('PIL.' + part)
        setattr(pil, part, mod)
        sys.modules['PIL.' + part] = mod
    sys.modules['PIL'] = pil


def yaz0_compress(src, depth=32):
    """Yaz0, as small as the game's own: matches of 3 to 273 bytes within 4 KiB
    (hash chains of 3 bytes), one step of lazy matching."""
    import struct
    n = len(src)
    out = bytearray(b'Yaz0' + struct.pack('>I', n) + bytes(8))
    heads = {}
    added = 0

    def index(upto):
        nonlocal added
        while added < min(upto, n - 2):
            key = src[added:added + 3]
            c = heads.get(key)
            if c is None:
                heads[key] = [added]
            else:
                c.append(added)
                if len(c) > depth * 2:
                    del c[:depth]
            added += 1

    def find(i):
        if i + 3 > n:
            return 0, 0
        index(i)
        chain = heads.get(src[i:i + 3])
        if not chain:
            return 0, 0
        best_len, best_dist, maxl = 0, 0, min(0x111, n - i)
        for p in reversed(chain[-depth:]):
            d = i - p
            if d > 0x1000:
                break
            if best_len and src[p + best_len] != src[i + best_len]:
                continue
            l = 3
            while l < maxl and src[p + l] == src[i + l]:
                l += 1
            if l > best_len:
                best_len, best_dist = l, d
                if l == maxl:
                    break
        return best_len, best_dist

    i = 0
    pending = None
    while i < n:
        code_at = len(out)
        out.append(0)
        code = 0
        for bit in range(8):
            if i >= n:
                break
            l, d = pending or find(i)
            pending = None
            if l >= 3 and l < 0x111:
                l2, d2 = find(i + 1)
                if l2 > l + 1:      # better to take one literal and the longer match
                    l = 0
                    pending = (l2, d2)
            if l >= 3:
                d -= 1
                if l >= 0x12:
                    out += bytes([d >> 8, d & 0xFF, l - 0x12])
                else:
                    out += bytes([((l - 2) << 4) | (d >> 8), d & 0xFF])
                i += l
            else:
                code |= 0x80 >> bit
                out.append(src[i])
                i += 1
        out[code_at] = code
    return bytes(out)


M64 = (1 << 64) - 1
P1, P2, P3, P4, P5 = 0x9E3779B185EBCA87, 0xC2B2AE3D27D4EB4F, 0x165667B19E3779F9, 0x85EBCA77C2B2AE63, 0x27D4EB2F165667C5


def xxh64(data, seed=0):
    """XXH64, as the game names a texture pack's pictures by (gx_hires.cpp)."""
    import struct
    rotl = lambda x, r: ((x << r) | (x >> (64 - r))) & M64
    rnd = lambda acc, v: (rotl((acc + v * P2) & M64, 31) * P1) & M64
    n, i = len(data), 0
    if n >= 32:
        v = [(seed + P1 + P2) & M64, (seed + P2) & M64, seed, (seed - P1) & M64]
        while n - i >= 32:
            for k in range(4):
                v[k] = rnd(v[k], struct.unpack_from('<Q', data, i + 8 * k)[0])
            i += 32
        h = (rotl(v[0], 1) + rotl(v[1], 7) + rotl(v[2], 12) + rotl(v[3], 18)) & M64
        for x in v:
            h = ((h ^ rnd(0, x)) * P1 + P4) & M64
    else:
        h = (seed + P5) & M64
    h = (h + n) & M64
    while n - i >= 8:
        h = (rotl(h ^ rnd(0, struct.unpack_from('<Q', data, i)[0]), 27) * P1 + P4) & M64
        i += 8
    if n - i >= 4:
        h = (rotl(h ^ (struct.unpack_from('<I', data, i)[0] * P1 & M64), 23) * P2 + P3) & M64
        i += 4
    while i < n:
        h = (rotl(h ^ (data[i] * P5 & M64), 11) * P1) & M64
        i += 1
    h ^= h >> 33; h = (h * P2) & M64
    h ^= h >> 29; h = (h * P3) & M64
    return h ^ (h >> 32)


def hd_picture(pack, svtx_path, bti):
    """The picture drawn 4 times as big (the .png beside its .svtx) into the pack's
    textures/, named as an HD texture pack names the game's texture it replaces, so
    with HD textures on it is as sharp as the pack's own."""
    import struct
    png = svtx_path[:-5] + '.png'
    if not os.path.exists(png):
        return
    fmt, w, h = bti[0], *struct.unpack('>HH', bti[2:6])
    tw, th = {0: (8, 8), 2: (8, 4), 5: (4, 4)}[fmt]
    texels = bti[0x20:0x20 + (-(-w // tw)) * (-(-h // th)) * 32]
    os.makedirs(os.path.join(pack, 'textures'), exist_ok=True)
    shutil.copyfile(png, os.path.join(pack, 'textures', 'tex1_%dx%d_%016x_%d.png' % (w, h, xxh64(texels), fmt)))


# archives the game unpacks into a fixed buffer (make_language_packs.py)
BUFFER = {'/data/game_6.szs': 0x64000, '/data/guide.szs': 0x64000}


def put_pictures(disc, folder, out):
    """Each pictures/<archive>/<file>.svtx as that archive's .bti, the disc's own
    header (wrap, filters) with this picture's format, size and texels. An
    archive with pictures is written whole (files/data/<archive>), its other
    replaced files (the text) put in too, and packed as small as the disc's
    (guide.szs and game_6.szs are kept packed in ARAM, which has little room to
    spare: an archive grown by the port's replacing inside it, or stored
    unpacked, left no room and the game crashed at start), and game_6.szs and
    guide.szs must still fit the game's buffer."""
    import struct
    from make_language_packs import Disc, Rarc, yaz0_decode, yaz0_store
    root = os.path.join(folder, 'pictures')
    if not os.path.isdir(root):
        return 0
    found = {}
    for base, _, names in os.walk(root):
        for n in sorted(names):
            if n.endswith('.svtx'):
                rel = os.path.relpath(os.path.join(base, n), root).replace(os.sep, '/')
                arc, _, member = rel.partition('.szs/')
                found.setdefault('/' + arc + '.szs', []).append(('/' + member[:-5] + '.bti', os.path.join(base, n)))
    us, done = Disc(disc), 0
    for arc in sorted(found):
        a = Rarc(yaz0_decode(us.read(arc)))
        n = 0
        for member, path in found[arc]:
            with open(path, 'rb') as f:
                data = f.read()
            if data[:4] != b'SVTX' or not a.has(member):
                print('  %s%s: not a picture this can put in, kept' % (arc, member), flush=True)
                continue
            fmt, w, h = struct.unpack('>BHH', data[4:9])
            old = a.get(member)
            if old[0] != fmt or old[8]:
                print('  %s%s: not the picture expected, kept' % (arc, member), flush=True)
                continue
            head = bytearray(old[:0x20])
            struct.pack_into('>HH', head, 2, w, h)
            head[0x10] = 0          # no mipmaps
            head[0x17] = 0          # max LOD
            head[0x18] = 1          # one image
            struct.pack_into('>I', head, 0x1C, 0x20)
            a.put(member, bytes(head) + data[9:])
            hd_picture(out, path, bytes(head) + data[9:])
            n += 1
        # the text already made for this archive, as files inside it
        inside = os.path.join(out, 'files', arc.strip('/'))
        moved = []
        if os.path.isdir(inside):
            for base, _, names in os.walk(inside):
                for m in names:
                    full = os.path.join(base, m)
                    member = '/' + os.path.relpath(full, inside).replace(os.sep, '/')
                    with open(full, 'rb') as f:
                        a.put(member, f.read())
                    moved.append(full)
        built = a.build()
        if len(built) > BUFFER.get(arc, 1 << 30):
            print('  %s would not fit the game\'s buffer with its pictures: they stay English' % arc, flush=True)
            continue
        if os.path.isdir(inside):
            shutil.rmtree(inside)
        with open(inside, 'wb') as f:
            f.write(yaz0_compress(built))
        done += n
    return done


def svtx_bti(old, data):
    """The disc's .bti `old` with an .svtx picture's format, size and texels, or None.
    b'SVTP' (format, width, height, x0, texels) is a picture of the old one's size
    that replaces only its blocks of texels from x0 on (the rest stays the disc's)."""
    import struct
    if data[:4] == b'SVTP':
        fmt, w, h, x0 = struct.unpack('>BHHH', data[4:11])
        if old[0] != fmt or old[8] or struct.unpack('>HH', old[2:6]) != (w, h):
            return None
        tw, th = {0: (8, 8), 2: (8, 4), 5: (4, 4)}[fmt]
        bw, size = -(-w // tw), 32
        texels = bytearray(old[struct.unpack('>I', old[0x1C:0x20])[0]:][:len(data) - 11])
        mine = data[11:]
        for k in range(len(mine) // size):
            if (k % bw) * tw >= x0:
                texels[k * size:(k + 1) * size] = mine[k * size:(k + 1) * size]
        data = b'SVTX' + data[4:9] + bytes(texels)
    if data[:4] != b'SVTX':
        return None
    fmt, w, h = struct.unpack('>BHH', data[4:9])
    if old[0] != fmt or old[8]:
        return None
    head = bytearray(old[:0x20])
    struct.pack_into('>HH', head, 2, w, h)
    head[0x10] = 0          # no mipmaps
    head[0x17] = 0          # max LOD
    head[0x18] = 1          # one image
    struct.pack_into('>I', head, 0x1C, 0x20)
    return bytes(head) + data[9:]


def build_disc_text(code, folder, disc, out):
    """A translation of a disc the kit doesn't know (Super Mario Eclipse): text.po's
    places are the disc's own (data/scene/x.szs/map/message.bmg:3). The text goes in
    as files inside their archives (the port replaces them as it loads); an archive
    with pictures, or one the game unpacks into a fixed buffer, is written whole,
    rebuilt with them in place."""
    import make_translation_pack as T
    from make_language_packs import Disc, Rarc, yaz0_decode, yaz0_store
    from make_translation_kit import messages, tag_text
    texts = {}
    for mid, ms, refs in T.parse_po(os.path.join(folder, 'text.po')):
        if ms:
            for f, i in refs:
                texts.setdefault(f, {})[i] = (mid, ms)
    us = Disc(disc)
    archives, loose, lines, stale = {}, {}, 0, 0
    changed, whole = {}, set(BUFFER)

    def archive(arc):
        if arc not in archives:
            archives[arc] = Rarc(yaz0_decode(us.read(arc)))
        return archives[arc]

    for f in sorted(texts):
        arc, sep, member = f.partition('.szs/')
        if sep:
            arc, member = '/' + arc + '.szs', '/' + member
            if '/' + f.split('.szs/')[0] + '.szs' not in us.files:
                stale += len(texts[f])
                continue
            a = archive(arc)
            if not a.has(member):
                stale += len(texts[f])
                continue
            old = a.get(member)
        elif '/' + f in us.files:
            old = us.read('/' + f)
        else:
            stale += len(texts[f])
            continue
        english = {k: tag_text(t) for k, t in messages(old)}
        new = {}
        for i, (mid, ms) in texts[f].items():
            if english.get(i) != mid:
                stale += 1
                continue
            new[i] = T.encode_text(ms, None)
        if not new:
            continue
        bmg = T.rebuild_bmg(old, new)
        if sep:
            a.put(member, bmg)
            changed.setdefault(arc, {})[member] = bmg
        else:
            loose['/' + f] = bmg
        lines += len(new)
    pics = 0
    root = os.path.join(folder, 'pictures')
    for base, _, names in os.walk(root):
        for n in sorted(names):
            if not n.endswith('.svtx'):
                continue
            rel = os.path.relpath(os.path.join(base, n), root).replace(os.sep, '/')
            arc, _, member = rel.partition('.szs/')
            arc, member = '/' + arc + '.szs', '/' + member[:-5] + '.bti'
            if arc not in us.files or not archive(arc).has(member):
                continue
            with open(os.path.join(base, n), 'rb') as f:
                bti = svtx_bti(archive(arc).get(member), f.read())
            if bti:
                archive(arc).put(member, bti)
                hd_picture(os.path.join(out, code), os.path.join(base, n), bti)
                whole.add(arc)
                pics += 1
    for arc, a in sorted(archives.items()):
        built = a.build() if arc in whole else None
        if built and len(built) > BUFFER.get(arc, 1 << 30):
            # bigger than the buffer (Eclipse's may be already): its text as files
            # inside it, as the port puts them in, and its pictures stay English
            print('  %s with its pictures would not fit the game\'s buffer: they stay English' % arc, flush=True)
            built = None
        if not built:
            for member, data in changed.get(arc, {}).items():
                path = os.path.join(out, code, 'files', arc.strip('/'), member.strip('/'))
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path, 'wb') as f:
                    f.write(data)
            continue
        path = os.path.join(out, code, 'files', arc.strip('/'))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'wb') as f:
            f.write(yaz0_compress(built))
    for p, data in loose.items():
        path = os.path.join(out, code, 'files', p.strip('/'))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'wb') as f:
            f.write(data)
    print('%d lines and %d pictures in %d files%s' % (lines, pics, len(archives) + len(loose),
          '; %d places skipped whose English differs from the .po' % stale if stale else ''), flush=True)


def disc_places(folder):
    """Whether text.po's places are a disc's own paths (not the kit's names)."""
    with open(os.path.join(folder, 'text.po'), encoding='utf-8') as f:
        for line in f:
            if line.startswith('#:'):
                return '.szs/' in line or '.bmg:' in line
    return False


def build(code, name, folder, md5, disc):
    check_code(code)
    install = os.path.join('mods', 'languages', code)
    os.makedirs(os.path.dirname(install), exist_ok=True)
    print('Building the %s language pack from your disc' % name, flush=True)
    kit = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'translation-kit')
    sys.path.insert(0, kit)
    without_pillow()
    import make_translation_pack
    tmp = tempfile.mkdtemp(prefix='.language-', dir=os.path.dirname(install))
    try:
        if disc_places(folder):
            build_disc_text(code, folder, disc, tmp)
        else:
            sys.argv = ['make_translation_pack.py', disc, os.path.join(folder, 'text.po'), code, tmp]
            make_translation_pack.main()
        if not os.path.isdir(os.path.join(tmp, code, 'files')):
            sys.exit('error: the translation built no files')
        n = 0 if disc_places(folder) else put_pictures(disc, folder, os.path.join(tmp, code))
        if n:
            print('%d pictures in %s' % (n, name), flush=True)
        with open(os.path.join(tmp, code, '.release'), 'w', encoding='utf-8') as f:
            json.dump({'name': name, 'file': os.path.basename(folder.rstrip('/\\')), 'md5': md5}, f, indent=2, ensure_ascii=False)
        if os.path.isdir(install):
            shutil.rmtree(install)
        os.replace(os.path.join(tmp, code), install)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print('Installed %s in %s.' % (name, install), flush=True)


def main():
    if len(sys.argv) > 3 and sys.argv[3] == '--build':
        return build(sys.argv[1], sys.argv[2], *sys.argv[4:7])
    code, name, url, md5, size = sys.argv[1:6]
    check_code(code)
    install = os.path.join('mods', 'languages', code)
    os.makedirs(os.path.dirname(install), exist_ok=True)
    print('Downloading Super Mario Sunshine language packs (%s)' % name, flush=True)
    print('  from %s' % url, flush=True)
    tmp = tempfile.mkdtemp(prefix='.language-', dir=os.path.dirname(install))
    try:
        archive = os.path.join(tmp, 'pack.zip')
        req = urllib.request.Request(url, headers={'User-Agent': 'SMS Launcher language installer'})
        h = hashlib.md5()
        with urllib.request.urlopen(req) as r, open(archive, 'wb') as f:
            while True:
                chunk = r.read(1 << 16)
                if not chunk:
                    break
                h.update(chunk)
                f.write(chunk)
        if h.hexdigest() != md5:
            sys.exit('error: the download does not match the expected release (MD5 %s, expected %s)'
                     % (h.hexdigest(), md5))
        with zipfile.ZipFile(archive) as z:
            names = [n for n in z.namelist() if not n.endswith('/')]
            if not names or any(not n.startswith(code + '/files/') or '..' in n.split('/') for n in names):
                sys.exit('error: the archive is not laid out as expected (%s/files/...)' % code)
            z.extractall(tmp)
        with open(os.path.join(tmp, code, '.release'), 'w', encoding='utf-8') as f:
            json.dump({'name': name, 'file': os.path.basename(url), 'md5': md5}, f, indent=2, ensure_ascii=False)
        if os.path.isdir(install):
            shutil.rmtree(install)
        os.replace(os.path.join(tmp, code), install)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print('Installed %s in %s.' % (name, install), flush=True)


if __name__ == '__main__':
    main()
