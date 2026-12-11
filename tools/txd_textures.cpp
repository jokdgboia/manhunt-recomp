// Decode the textures in the game's PS2 texture dictionaries (.TXD files, RenderWare)
// exactly the way the engine sees them, and name each by the engine's content hash.
//
//   txd_textures OUT_DIR ROOT TXD...
//
// For every texture: upload its pixels and palette into an empty 4 MB GS memory with
// the engine's own memory code (ps2_gs_memory.cpp), the way the game's RenderWare
// uploads them (8-bit pictures as 32-bit blocks, 4-bit ones as 16-bit blocks), load
// the palette the way the engine's GS does (CSM1), read the picture back texel by
// texel in its drawing format, and hash it with gs_hires::contentHash. The result is
// the name the engine gives that texture in recomp/textures/dump/ and looks up in
// replace/, without playing the game.
//
// Writes OUT_DIR/<hash>.png (alpha 0-255, as the engine's dumps) once per hash and
// prints one line per texture: hash, width, height, psm, max alpha (GS units),
// file (relative to ROOT), texture name, note. Built and run by tools/textures.py
// ("extract"); needs zlib (part of macOS).
#include "runtime/gs/ps2_gs_memory.h"

#include <zlib.h>

#include <algorithm>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <string>
#include <vector>

namespace fs = std::filesystem;

namespace
{
    enum : uint32_t
    {
        PSM_CT32 = 0x00,
        PSM_CT24 = 0x01,
        PSM_CT16 = 0x02,
        PSM_CT16S = 0x0A,
        PSM_T8 = 0x13,
        PSM_T4 = 0x14,
    };

    // gs_hires::contentHash, copied verbatim: the names in dump/ and replace/.
    uint64_t contentHash(uint32_t width, uint32_t height, const uint32_t *rgba, size_t count)
    {
        uint64_t h = 0x4D414E48554E5458ull ^ ((static_cast<uint64_t>(width) << 32) | height);
        size_t i = 0;
        for (; i + 1u < count; i += 2u)
        {
            uint64_t pair;
            std::memcpy(&pair, rgba + i, sizeof(pair));
            h = (h ^ pair) * 0x9E3779B97F4A7C15ull;
            h ^= h >> 29;
        }
        if (i < count)
        {
            h = (h ^ rgba[i]) * 0x9E3779B97F4A7C15ull;
            h ^= h >> 29;
        }
        h ^= h >> 33;
        h *= 0xFF51AFD7ED558CCDull;
        h ^= h >> 33;
        return h;
    }

    // gs_cpu_backend.cpp helpers, same rules.
    uint32_t swizzleClutIndexCSM1(uint32_t index)
    {
        return (index & ~0x18u) | ((index & 0x08u) << 1u) | ((index & 0x10u) >> 1u);
    }

    uint32_t rgba5551ToRgba8888(uint16_t c)
    {
        const uint32_t r = ((c >> 0) & 0x1Fu) << 3;
        const uint32_t g = ((c >> 5) & 0x1Fu) << 3;
        const uint32_t b = ((c >> 10) & 0x1Fu) << 3;
        const uint32_t a = ((c >> 15) & 0x01u) << 7;
        return r | (g << 8) | (b << 16) | (a << 24);
    }

    // TEXA as RenderWare leaves it (TA0 = 0, TA1 = 0x80, AEM = 0); only 16- and
    // 24-bit texels use it, and Manhunt's dictionaries have none.
    uint32_t applyTexa(uint32_t psm, uint32_t texel)
    {
        if (psm == PSM_CT32)
            return texel;
        uint32_t a = (texel >> 24) & 0xFFu;
        if (psm == PSM_CT24)
            a = 0x00u;
        else if (psm == PSM_CT16 || psm == PSM_CT16S)
            a = (a & 0x80u) ? 0x80u : 0x00u;
        return (texel & 0x00FFFFFFu) | (a << 24);
    }

    uint8_t alphaToPng(uint32_t a)
    {
        return a >= 128u ? 255u : static_cast<uint8_t>((a * 255u + 64u) / 128u);
    }

    struct Reader
    {
        const std::vector<uint8_t> &b;
        bool ok(size_t off, size_t n) const { return off <= b.size() && n <= b.size() - off; }
        uint32_t u32(size_t off) const
        {
            uint32_t v = 0;
            std::memcpy(&v, b.data() + off, 4);
            return v;
        }
        uint64_t u64(size_t off) const
        {
            uint64_t v = 0;
            std::memcpy(&v, b.data() + off, 8);
            return v;
        }
    };

    struct Image
    {
        uint32_t trxpos = 0, trxreg = 0;
        const uint8_t *data = nullptr;
        size_t size = 0;
    };

    // GIF packets (PACKED A+D register writes, then IMAGE data). False if the
    // bytes do not parse as packets.
    bool parseGif(const uint8_t *p, size_t size, std::vector<Image> &out)
    {
        size_t off = 0;
        uint32_t trxpos = 0, trxreg = 0;
        bool sawImage = false;
        while (off + 16u <= size)
        {
            uint64_t lo, hi;
            std::memcpy(&lo, p + off, 8);
            std::memcpy(&hi, p + off + 8, 8);
            off += 16u;
            const uint32_t nloop = static_cast<uint32_t>(lo & 0x7FFFu);
            const uint32_t flg = static_cast<uint32_t>((lo >> 58) & 3u);
            uint32_t nreg = static_cast<uint32_t>((lo >> 60) & 0xFu);
            if (nreg == 0u)
                nreg = 16u;
            if (flg == 0u)
            {
                const size_t bytes = static_cast<size_t>(nloop) * nreg * 16u;
                if (bytes > size - off)
                    return false;
                for (uint32_t i = 0; i < nloop; ++i)
                    for (uint32_t r = 0; r < nreg; ++r)
                    {
                        const uint32_t reg = static_cast<uint32_t>((hi >> (4u * r)) & 0xFu);
                        uint64_t data, addr;
                        std::memcpy(&data, p + off, 8);
                        std::memcpy(&addr, p + off + 8, 8);
                        off += 16u;
                        if (reg != 0xEu)
                            continue; // only A+D carries the transfer registers
                        if ((addr & 0xFFu) == 0x51u)
                            trxpos = static_cast<uint32_t>(data >> 32); // DSAX/DSAY
                        else if ((addr & 0xFFu) == 0x52u)
                            trxreg = static_cast<uint32_t>(data & 0xFFFu) | (static_cast<uint32_t>((data >> 32) & 0xFFFu) << 16);
                    }
            }
            else if (flg == 2u || flg == 3u)
            {
                const size_t bytes = static_cast<size_t>(nloop) * 16u;
                if (bytes > size - off)
                    return false;
                out.push_back(Image{trxpos, trxreg, p + off, bytes});
                off += bytes;
                sawImage = true;
            }
            else
                return false;
        }
        return sawImage;
    }

    // Host -> local transfer of one image into GS memory (row by row, left to right).
    void upload(uint8_t *vram, uint32_t dpsm, uint32_t dbp, uint32_t dbw, const Image &img)
    {
        const uint32_t dsax = img.trxpos & 0x7FFu, dsay = (img.trxpos >> 16) & 0x7FFu;
        const uint32_t rrw = img.trxreg & 0xFFFu, rrh = (img.trxreg >> 16) & 0xFFFu;
        const uint8_t *src = img.data;
        const size_t n = static_cast<size_t>(rrw) * rrh;
        for (size_t i = 0; i < n; ++i)
        {
            const uint32_t x = dsax + static_cast<uint32_t>(i % rrw), y = dsay + static_cast<uint32_t>(i / rrw);
            switch (dpsm)
            {
            case PSM_CT32:
            {
                if ((i + 1u) * 4u > img.size)
                    return;
                uint32_t v;
                std::memcpy(&v, src + i * 4u, 4);
                GSMem::WriteCT32(vram, dbp, dbw, x, y, v);
                break;
            }
            case PSM_CT16:
            {
                if ((i + 1u) * 2u > img.size)
                    return;
                uint16_t v;
                std::memcpy(&v, src + i * 2u, 2);
                GSMem::WriteCT16(vram, dbp, dbw, x, y, v);
                break;
            }
            case PSM_T8:
                if (i >= img.size)
                    return;
                GSMem::WriteP8(vram, dbp, dbw, x, y, src[i]);
                break;
            case PSM_T4:
                if (i / 2u >= img.size)
                    return;
                GSMem::WriteP4(vram, dbp, dbw, x, y, (src[i / 2u] >> ((i & 1u) * 4u)) & 0xFu);
                break;
            default:
                return;
            }
        }
    }

    uint32_t bytesPerPixelX2(uint32_t psm) // bytes per pixel times two
    {
        switch (psm)
        {
        case PSM_CT32: return 8u;
        case PSM_CT24: return 6u;
        case PSM_CT16: case PSM_CT16S: return 4u;
        case PSM_T8: return 2u;
        case PSM_T4: return 1u;
        default: return 0u;
        }
    }

    bool writePng(const fs::path &path, uint32_t w, uint32_t h, const std::vector<uint32_t> &rgba)
    {
        std::vector<uint8_t> raw;
        raw.reserve(static_cast<size_t>(h) * (w * 4u + 1u));
        for (uint32_t y = 0; y < h; ++y)
        {
            raw.push_back(0); // filter: none
            for (uint32_t x = 0; x < w; ++x)
            {
                const uint32_t c = rgba[static_cast<size_t>(y) * w + x];
                raw.push_back(static_cast<uint8_t>(c));
                raw.push_back(static_cast<uint8_t>(c >> 8));
                raw.push_back(static_cast<uint8_t>(c >> 16));
                raw.push_back(alphaToPng(c >> 24));
            }
        }
        uLongf zsize = compressBound(static_cast<uLong>(raw.size()));
        std::vector<uint8_t> z(zsize);
        if (compress2(z.data(), &zsize, raw.data(), static_cast<uLong>(raw.size()), 6) != Z_OK)
            return false;
        z.resize(zsize);
        std::vector<uint8_t> png = {0x89, 'P', 'N', 'G', '\r', '\n', 0x1A, '\n'};
        auto chunk = [&](const char *type, const std::vector<uint8_t> &data)
        {
            const uint32_t len = static_cast<uint32_t>(data.size());
            for (int s = 24; s >= 0; s -= 8)
                png.push_back(static_cast<uint8_t>(len >> s));
            const size_t start = png.size();
            png.insert(png.end(), type, type + 4);
            png.insert(png.end(), data.begin(), data.end());
            const uint32_t crc = static_cast<uint32_t>(crc32(0, png.data() + start, static_cast<uInt>(png.size() - start)));
            for (int s = 24; s >= 0; s -= 8)
                png.push_back(static_cast<uint8_t>(crc >> s));
        };
        std::vector<uint8_t> ihdr;
        for (uint32_t v : {w, h})
            for (int s = 24; s >= 0; s -= 8)
                ihdr.push_back(static_cast<uint8_t>(v >> s));
        ihdr.insert(ihdr.end(), {8, 6, 0, 0, 0}); // 8-bit RGBA
        chunk("IHDR", ihdr);
        chunk("IDAT", z);
        chunk("IEND", {});
        const fs::path tmp = path.string() + ".tmp";
        {
            std::ofstream f(tmp, std::ios::binary);
            f.write(reinterpret_cast<const char *>(png.data()), static_cast<std::streamsize>(png.size()));
            if (!f)
                return false;
        }
        fs::rename(tmp, path);
        return true;
    }

    struct Context
    {
        fs::path out;
        fs::path root;
        std::vector<uint8_t> vram = std::vector<uint8_t>(GSMem::MEMORY_SIZE);
        GSMem::TexturePageCache cache;
        size_t written = 0, textures = 0, failed = 0;
    };

    std::string field(const std::vector<uint8_t> &b, size_t off, size_t size)
    {
        std::string s(reinterpret_cast<const char *>(b.data() + off), size);
        const size_t nul = s.find('\0');
        if (nul != std::string::npos)
            s.resize(nul);
        for (char &c : s)
            if (c == '\t' || c == '\n' || c == '\r')
                c = ' ';
        return s;
    }

    void decodeNative(Context &ctx, const std::vector<uint8_t> &b, size_t off, size_t end, const std::string &file)
    {
        Reader r{b};
        struct Item { uint32_t type; size_t off, size; };
        std::vector<Item> items;
        for (size_t p = off; p + 12u <= end;)
        {
            const uint32_t t = r.u32(p), s = r.u32(p + 4);
            if (!r.ok(p + 12u, s))
                break;
            items.push_back(Item{t, p + 12u, s});
            p += 12u + s;
        }
        auto report = [&](const std::string &name, const char *note)
        {
            ++ctx.failed;
            std::printf("-\t0\t0\t0\t0\t%s\t%s\t%s\n", file.c_str(), name.c_str(), note);
        };
        if (items.size() < 4u || items[0].type != 1u || items[1].type != 2u || items[2].type != 2u || items[3].type != 1u)
            return report("?", "not a texture native");
        const std::string name = field(b, items[1].off, items[1].size);
        if (items[0].size < 4u || r.u32(items[0].off) != 0x00325350u)
            return report(name, "not a PS2 texture");
        // Raster: a struct with the header (64 bytes) and a struct with the data.
        const size_t rs = items[3].off;
        if (!r.ok(rs, 12u) || r.u32(rs) != 1u || r.u32(rs + 4u) < 64u)
            return report(name, "no raster header");
        const size_t hdr = rs + 12u;
        const size_t dataChunk = hdr + r.u32(rs + 4u);
        if (!r.ok(dataChunk, 12u) || !r.ok(dataChunk + 12u, r.u32(dataChunk + 4u)))
            return report(name, "no raster data");
        const uint8_t *data = b.data() + dataChunk + 12u;
        const size_t dataSize = r.u32(dataChunk + 4u);
        const uint32_t rasterW = r.u32(hdr), rasterH = r.u32(hdr + 4u);
        const uint64_t tex0 = r.u64(hdr + 16u);
        const uint32_t pixSize = r.u32(hdr + 48u), palSize = r.u32(hdr + 52u);
        const uint32_t tbw = static_cast<uint32_t>((tex0 >> 14) & 0x3Fu);
        const uint32_t psm = static_cast<uint32_t>((tex0 >> 20) & 0x3Fu);
        const uint32_t tw = static_cast<uint32_t>((tex0 >> 26) & 0xFu);
        const uint32_t th = static_cast<uint32_t>((tex0 >> 30) & 0xFu);
        const uint32_t cpsm = static_cast<uint32_t>((tex0 >> 51) & 0xFu);
        const uint32_t csm = static_cast<uint32_t>((tex0 >> 55) & 0x1u);
        const uint32_t csa = static_cast<uint32_t>((tex0 >> 56) & 0x1Fu);
        if (pixSize > dataSize || palSize > dataSize - pixSize)
            return report(name, "sizes past the data");
        const bool indexed = psm == PSM_T8 || psm == PSM_T4;
        if (!bytesPerPixelX2(psm) || (indexed && cpsm != PSM_CT32 && cpsm != PSM_CT16 && cpsm != PSM_CT16S))
            return report(name, "format not handled");

        std::fill(ctx.vram.begin(), ctx.vram.end(), 0);
        ctx.cache.Invalidate();
        uint8_t *vram = ctx.vram.data();
        const uint32_t tbp = 0u;
        const uint32_t cbp = 12288u; // 3 MB in: clear of any texture

        // Pixels. RenderWare uploads 8-bit pictures as 32-bit and 4-bit ones as
        // 16-bit (half the width and height), whole pages either way; the
        // buffer width follows (a 32-bit page is half as wide as an 8-bit one).
        std::vector<Image> pix;
        const char *note = "";
        if (!parseGif(data, pixSize, pix))
        {
            // No packets: the bare picture, uploaded in its own format.
            pix.clear();
            pix.push_back(Image{0u, rasterW | (rasterH << 16), data, pixSize});
            note = "raw";
        }
        {
            const Image &img = pix.front(); // level 0 (no dictionary here has mipmaps)
            const uint32_t rrw = img.trxreg & 0xFFFu, rrh = (img.trxreg >> 16) & 0xFFFu;
            const size_t px = static_cast<size_t>(rrw) * rrh;
            uint32_t dpsm = psm, dbw = tbw;
            if (psm != PSM_CT32 && px * 8u == img.size * 2u)
                dpsm = PSM_CT32, dbw = tbw >> 1;
            else if (psm != PSM_CT16 && px * 4u == img.size * 2u)
                dpsm = PSM_CT16, dbw = tbw >> 1;
            else if (px * bytesPerPixelX2(psm) != img.size * 2u)
                note = "size mismatch";
            if (img.trxpos != 0u)
                note = "picture not at its buffer's start";
            upload(vram, dpsm, tbp, dbw, img);
        }

        // Palette and its load (CSM1, or CSM2's straight row).
        std::vector<uint32_t> clut(512u, 0u);
        if (indexed)
        {
            std::vector<Image> pal;
            if (!parseGif(data + pixSize, palSize, pal))
            {
                pal.clear();
                const uint32_t entries = psm == PSM_T4 ? 16u : 256u;
                const uint32_t pw = psm == PSM_T4 ? 8u : 16u;
                (void)entries;
                pal.push_back(Image{0u, pw | ((psm == PSM_T4 ? 2u : 16u) << 16), data + pixSize, palSize});
            }
            // Small pictures carry their palette in their own pages, below the
            // picture (TRXPOS 0,64 and so on), with TEX0's CBP pointing there.
            // The palette is the same block-aligned rectangle wherever it sits,
            // so it goes to the start of its own buffer here.
            for (Image img : pal)
            {
                img.trxpos = 0u;
                upload(vram, cpsm == PSM_CT32 ? PSM_CT32 : PSM_CT16, cbp, 1u, img);
            }
            const bool fourBit = psm == PSM_T4;
            const bool sixteenBit = cpsm == PSM_CT16 || cpsm == PSM_CT16S;
            const uint32_t entryCount = fourBit ? 16u : 256u;
            const uint32_t destinationBase = (csa & (sixteenBit ? 0x1Fu : 0x0Fu)) << 4u;
            const bool suffix = csm == 0u && !sixteenBit && !fourBit;
            for (uint32_t entry = suffix ? destinationBase : 0u; entry < entryCount; ++entry)
            {
                uint32_t sx = entry, sy = 0u;
                if (csm == 0u)
                {
                    const uint32_t si = swizzleClutIndexCSM1(entry);
                    sx = si & 0x0Fu;
                    sy = si >> 4u;
                }
                const uint32_t raw = GSMem::ReadTexture(ctx.cache, vram, cpsm, cbp, 1u, sx, sy);
                const uint32_t dest = (suffix ? entry : destinationBase + entry) & (sixteenBit ? 0x1FFu : 0xFFu);
                clut[dest] = raw;
            }
            if (sixteenBit)
                for (uint32_t &c : clut)
                    c = applyTexa(cpsm, rgba5551ToRgba8888(static_cast<uint16_t>(c)));
        }

        // The picture as the engine decodes it (DecodeHiresTextureUnlocked).
        const uint32_t width = 1u << std::min(tw, 10u), height = 1u << std::min(th, 10u);
        std::vector<uint32_t> rgba(static_cast<size_t>(width) * height);
        const uint32_t clutBase = (csa & ((cpsm == PSM_CT16 || cpsm == PSM_CT16S) ? 0x1Fu : 0x0Fu)) << 4u;
        uint32_t maxAlpha = 0u;
        for (uint32_t v = 0; v < height; ++v)
            for (uint32_t u = 0; u < width; ++u)
            {
                const uint32_t raw = GSMem::ReadTexture(ctx.cache, vram, psm, tbp, tbw, u, v);
                uint32_t c = 0xFFFF00FFu;
                if (psm == PSM_CT32 || psm == PSM_CT24)
                    c = applyTexa(psm, raw);
                else if (psm == PSM_CT16 || psm == PSM_CT16S)
                    c = applyTexa(psm, rgba5551ToRgba8888(static_cast<uint16_t>(raw)));
                else
                {
                    const uint32_t index = psm == PSM_T4 ? (raw & 0x0Fu) : (raw & 0xFFu);
                    c = clut[(clutBase + index) & 0x1FFu];
                }
                rgba[static_cast<size_t>(v) * width + u] = c;
                maxAlpha = std::max(maxAlpha, c >> 24);
            }
        const uint64_t hash = contentHash(width, height, rgba.data(), rgba.size());
        char hex[17];
        std::snprintf(hex, sizeof(hex), "%016llx", static_cast<unsigned long long>(hash));
        const fs::path png = ctx.out / (std::string(hex) + ".png");
        if (!fs::exists(png))
        {
            if (!writePng(png, width, height, rgba))
                return report(name, "could not write the picture");
            ++ctx.written;
        }
        ++ctx.textures;
        if (!*note && (rasterW != width || rasterH != height))
            note = "raster size differs";
        std::printf("%s\t%u\t%u\t%u\t%u\t%s\t%s\t%s\n", hex, width, height, psm, maxAlpha, file.c_str(), name.c_str(), note);
    }

    void decodeFile(Context &ctx, const fs::path &path)
    {
        std::ifstream f(path, std::ios::binary);
        std::vector<uint8_t> b((std::istreambuf_iterator<char>(f)), std::istreambuf_iterator<char>());
        Reader r{b};
        std::string file = fs::relative(path, ctx.root).generic_string();
        if (!r.ok(0, 12) || r.u32(0) != 0x16u)
        {
            std::printf("-\t0\t0\t0\t0\t%s\t-\tnot a texture dictionary\n", file.c_str());
            ++ctx.failed;
            return;
        }
        const size_t end = std::min(b.size(), static_cast<size_t>(12u) + r.u32(4));
        size_t p = 12u;
        if (r.ok(p, 12u) && r.u32(p) == 1u)
            p += 12u + r.u32(p + 4u); // count and device
        while (p + 12u <= end)
        {
            const uint32_t t = r.u32(p), s = r.u32(p + 4u);
            if (!r.ok(p + 12u, s))
                break;
            if (t == 0x15u)
                decodeNative(ctx, b, p + 12u, p + 12u + s, file);
            p += 12u + s;
        }
    }
}

int main(int argc, char **argv)
{
    if (argc < 4)
    {
        std::fprintf(stderr, "usage: %s OUT_DIR ROOT TXD...\n", argv[0]);
        return 2;
    }
    GSMem::InitLookupTables(); // the engine does this at startup
    Context ctx;
    ctx.out = argv[1];
    ctx.root = argv[2];
    fs::create_directories(ctx.out);
    for (int i = 3; i < argc; ++i)
        decodeFile(ctx, argv[i]);
    std::fprintf(stderr, "%zu textures, %zu new pictures, %zu not decoded\n", ctx.textures, ctx.written, ctx.failed);
    return 0;
}
