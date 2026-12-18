// native/src/host/method_table_link.h -- the method table's declaration
// check, Python-free (C runtime phase 2 Task 6; method_table.h).
//
// method_table.cc expands every family's .def into four arrays: the
// METHOD ids ("Class.Name", in registry order), the DOC notes, the ENGINE
// notes and the EXTENSION notes (Task 7). link_notes() attaches each note
// to its entry and names every declaration error: a repeated METHOD, a
// repeated DOC, ENGINE or EXTENSION for one entry, a note naming no METHOD,
// an entry marked both ENGINE and EXTENSION. A table with any problem is
// refused (method_table::entries() is empty, the Python surface and the
// module import raise SystemError). Header-only so host_tests can feed it
// crafted arrays (native/tests/host/method_table_link_test.cc).
#pragma once

#include <cstddef>
#include <cstring>
#include <span>
#include <string>
#include <vector>

namespace dauntless::host::method_table {

struct Note {
    const char* id;    // "Class.Name"
    const char* text;  // the DOC text / the ENGINE removal track
};

struct Links {
    std::vector<const char*> doc;     // per entry: its DOC text, or nullptr
    std::vector<const char*> engine;  // per entry: its ENGINE mark, or nullptr
    std::vector<const char*> extension;  // per entry: its EXTENSION mark, or nullptr
    std::string problem;              // empty: the declaration is consistent
};

inline int link_index(std::span<const char* const> ids, std::size_t end, const char* id) {
    for (std::size_t i = 0; i < end; ++i)
        if (std::strcmp(ids[i], id) == 0) return static_cast<int>(i);
    return -1;
}

inline Links link_notes(std::span<const char* const> ids, std::span<const Note> docs,
                        std::span<const Note> engine,
                        std::span<const Note> extension = {}) {
    Links l;
    l.doc.assign(ids.size(), nullptr);
    l.engine.assign(ids.size(), nullptr);
    l.extension.assign(ids.size(), nullptr);
    for (std::size_t i = 0; i < ids.size(); ++i)
        if (link_index(ids, i, ids[i]) >= 0) l.problem += std::string(" repeated METHOD ") + ids[i];
    auto attach = [&](std::span<const Note> notes, std::vector<const char*>& out,
                      const char* what) {
        for (const Note& n : notes) {
            const int i = link_index(ids, ids.size(), n.id);
            if (i < 0) {
                l.problem += std::string(" ") + what + " for no METHOD " + n.id;
                continue;
            }
            if (out[static_cast<std::size_t>(i)] != nullptr)
                l.problem += std::string(" repeated ") + what + " " + n.id;
            out[static_cast<std::size_t>(i)] = n.text;
        }
    };
    attach(docs, l.doc, "DOC");
    attach(engine, l.engine, "ENGINE");
    attach(extension, l.extension, "EXTENSION");
    for (std::size_t i = 0; i < ids.size(); ++i)
        if (l.engine[i] != nullptr && l.extension[i] != nullptr)
            l.problem += std::string(" ENGINE and EXTENSION for ") + ids[i];
    return l;
}

}  // namespace dauntless::host::method_table
