// The method table's declaration check (method_table_link.h; C runtime
// phase 2 Task 6 review): crafted METHOD / DOC / ENGINE arrays.
#include <gtest/gtest.h>
#include "method_table_link.h"

#include <span>
#include <string>
#include <vector>

namespace mt = dauntless::host::method_table;

namespace {

mt::Links run(std::vector<const char*> ids, std::vector<mt::Note> docs,
              std::vector<mt::Note> engine) {
    return mt::link_notes(ids, docs, engine);
}

bool has(const std::string& problem, const std::string& what) {
    return problem.find(what) != std::string::npos;
}

}  // namespace

TEST(MethodTableLink, AConsistentTableLinksEveryNote) {
    const auto l = run({"A.x", "A.y", "B.z"}, {{"A.y", "doc y"}, {"A.x", "doc x"}},
                       {{"B.z", "T20: why"}});
    EXPECT_TRUE(l.problem.empty()) << l.problem;
    ASSERT_EQ(l.doc.size(), 3u);
    EXPECT_STREQ(l.doc[0], "doc x");
    EXPECT_STREQ(l.doc[1], "doc y");
    EXPECT_EQ(l.doc[2], nullptr);
    EXPECT_EQ(l.engine[0], nullptr);
    EXPECT_STREQ(l.engine[2], "T20: why");
}

TEST(MethodTableLink, AnEmptyTableIsConsistent) {
    EXPECT_TRUE(run({}, {}, {}).problem.empty());
}

TEST(MethodTableLink, ARepeatedMethodIsAProblem) {
    const auto l = run({"A.x", "B.y", "A.x"}, {}, {});
    EXPECT_TRUE(has(l.problem, "repeated METHOD A.x")) << l.problem;
}

TEST(MethodTableLink, ARepeatedDocIsAProblem) {
    const auto l = run({"A.x"}, {{"A.x", "one"}, {"A.x", "two"}}, {});
    EXPECT_TRUE(has(l.problem, "repeated DOC A.x")) << l.problem;
}

TEST(MethodTableLink, ARepeatedEngineIsAProblem) {
    const auto l = run({"A.x"}, {}, {{"A.x", "T12: a"}, {"A.x", "T20: b"}});
    EXPECT_TRUE(has(l.problem, "repeated ENGINE A.x")) << l.problem;
}

TEST(MethodTableLink, AnOrphanDocIsAProblem) {
    const auto l = run({"A.x"}, {{"A.y", "nobody's"}}, {});
    EXPECT_TRUE(has(l.problem, "DOC for no METHOD A.y")) << l.problem;
}

TEST(MethodTableLink, AnOrphanEngineIsAProblem) {
    const auto l = run({"A.x"}, {}, {{"B.q", "T20: nobody's"}});
    EXPECT_TRUE(has(l.problem, "ENGINE for no METHOD B.q")) << l.problem;
}

TEST(MethodTableLink, EveryProblemIsNamed) {
    const auto l = run({"A.x", "A.x"}, {{"Z.z", "d"}}, {{"Y.y", "e"}});
    EXPECT_TRUE(has(l.problem, "repeated METHOD A.x"));
    EXPECT_TRUE(has(l.problem, "DOC for no METHOD Z.z"));
    EXPECT_TRUE(has(l.problem, "ENGINE for no METHOD Y.y"));
}

// C runtime phase 2 Task 7: the EXTENSION mark (ours, permanent, pinned).
TEST(MethodTableLink, AnExtensionLinksToItsEntry) {
    const auto l = mt::link_notes(std::vector<const char*>{"A.x", "A.y"},
                                  std::vector<mt::Note>{},
                                  std::vector<mt::Note>{},
                                  std::vector<mt::Note>{{"A.y", "ours: why"}});
    EXPECT_TRUE(l.problem.empty()) << l.problem;
    ASSERT_EQ(l.extension.size(), 2u);
    EXPECT_EQ(l.extension[0], nullptr);
    EXPECT_STREQ(l.extension[1], "ours: why");
}

TEST(MethodTableLink, AnOrphanOrRepeatedExtensionIsAProblem) {
    const auto l = mt::link_notes(
        std::vector<const char*>{"A.x"}, std::vector<mt::Note>{},
        std::vector<mt::Note>{},
        std::vector<mt::Note>{{"A.y", "ours: a"}, {"A.x", "ours: b"}, {"A.x", "ours: c"}});
    EXPECT_TRUE(has(l.problem, "EXTENSION for no METHOD A.y")) << l.problem;
    EXPECT_TRUE(has(l.problem, "repeated EXTENSION A.x")) << l.problem;
}

TEST(MethodTableLink, AnEntryBothEngineAndExtensionIsAProblem) {
    const auto l = mt::link_notes(std::vector<const char*>{"A.x"}, std::vector<mt::Note>{},
                                  std::vector<mt::Note>{{"A.x", "T20: a"}},
                                  std::vector<mt::Note>{{"A.x", "ours: b"}});
    EXPECT_TRUE(has(l.problem, "ENGINE and EXTENSION for A.x")) << l.problem;
}
