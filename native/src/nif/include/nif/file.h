// native/src/nif/include/nif/file.h
#pragma once

#include <nif/block.h>
#include <nif/version.h>

#include <cstdint>
#include <filesystem>
#include <string>
#include <vector>

namespace nif {

struct File {
    Version version{};
    std::vector<Block> blocks;
    /// v3.x stores a 4-byte link ID with each block (the value following
    /// the type name, before the body). Indices in this vector are parallel
    /// to `blocks`. Used by the resolver to map cross-block references.
    std::vector<std::uint32_t> block_ids;
    BlockHandle root{};
    std::vector<std::string> header_lines;
    std::filesystem::path source;
    /// True when the walker reached the "End Of File" sentinel block; false
    /// if it stopped earlier (e.g., on an unimplemented block type during
    /// the early phases when only some parsers are registered).
    bool eof_reached = false;
    /// Populated when the walker stopped on an unknown block type. Empty
    /// when eof_reached is true or when an exception was thrown.
    std::string stopped_at_block_type;
    /// Block-array indices of the NiTriShapes a mesh fix ADDED (no stock
    /// shape behind them), ascending. Set by assets::apply_mesh_fix only;
    /// the NIF parser and writers ignore it.
    std::vector<std::uint32_t> added_shape_blocks;

    File() = default;
    File(const File&) = delete;
    File(File&&) = default;
    File& operator=(const File&) = delete;
    File& operator=(File&&) = default;
};

File load(const std::filesystem::path& path);

}  // namespace nif
