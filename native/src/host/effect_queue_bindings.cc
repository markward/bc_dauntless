// native/src/host/effect_queue_bindings.cc -- see effect_queue_bindings.h.
//
// THE COMBAT EFFECT QUEUE'S BINDINGS, moved out of host_bindings.cc's combat
// mirror scope unchanged (C runtime phase 2 hygiene, Task 3 slice 3.12; Mark
// 2026-12-02: the scope is split per system): the queue entries' resolver
// (combat_write_apply.h) and the combat effect queue: its release, kinds,
// posts, take, drain and counts (combat_effect_queue.h). One module-body
// block, an install called at its old place in PYBIND11_MODULE. Not on
// DAUNTLESS_HOST_EXACT_FP_SOURCES.
#include "effect_queue_bindings.h"

#include <pybind11/pybind11.h>
#include <pybind11/stl.h>

#include <array>
#include <cstdint>
#include <optional>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

#include "combat_effect_queue.h"
#include "combat_write_apply.h"
#include "damage_bindings.h"
#include "gil_guard.h"
#include "store_offmain.h"
#include "dauntless/combat/damage.h"
#include "dauntless/combat/mirror.h"

namespace py = pybind11;

namespace effect_queue_bindings {

namespace cb = dauntless::combat;

void install(py::module_& m) {
        // ── The queue entries' resolver (combat_write_apply.h) ───────────
        m.def("combat_applier_install",
              [](py::handle ctx) {
                  PyObject* prev =
                      dauntless::host::write_applier().set_context(ctx.ptr());
                  if (prev == nullptr) throw py::error_already_set();
                  return py::reinterpret_steal<py::object>(prev);
              },
              py::arg("ctx"),
              "Install the resolver context (pins, registry), or None; "
              "returns the previous one (the driver restores it when its "
              "session ends).");

        // ── The combat effect queue (combat_effect_queue.h) ──────────────
        // Entries come out as (kind, native, operands): a kernel's operands
        // are handles (int) and numbers (float), Python's the objects it
        // posted. engine/appc/effect_queue.py delivers them.
        {
            namespace hq = dauntless::host;
            hq::effect_queue().set_release([](void* p) {
                DAUNTLESS_REQUIRE_GIL("EffectQueue release");
                Py_DECREF(static_cast<PyObject*>(p));
            });
            auto kind_of = [](long k) {
                if (k < 0 || k >= static_cast<long>(hq::EffectKind::kCount))
                    throw py::value_error("combat effect: unknown kind");
                return static_cast<hq::EffectKind>(k);
            };
            m.def("combat_effect_kinds", [] {
                py::dict d;
                for (int i = 0;
                     i < static_cast<int>(hq::EffectKind::kCount); ++i)
                    d[hq::effect_kind_name(static_cast<hq::EffectKind>(i))] =
                        i;
                return d;
            });
            m.def("combat_effect_post",
                  [kind_of](long kind, py::args objs) {
                      dauntless::host::store_offmain::require_main("combat_effect_post");
                      const hq::EffectKind k = kind_of(kind);
                      if (objs.size() > hq::EffectEntry::kMaxOperands)
                          throw py::value_error(
                              "combat effect: too many operands");
                      // A damage kind's frozen layout (effect_kind_operands):
                      // its operand count.
                      if (const char* layout = hq::effect_kind_operands(k);
                          layout != nullptr &&
                          std::strlen(layout) != objs.size())
                          throw py::value_error(
                              std::string("combat effect: ") +
                              hq::effect_kind_name(k) + " takes " +
                              std::to_string(std::strlen(layout)) +
                              " operands");
                      void* ptrs[hq::EffectEntry::kMaxOperands];
                      size_t n = 0;
                      for (py::handle o : objs)
                          ptrs[n++] = Py_NewRef(o.ptr());
                      hq::effect_queue().append_objects(
                          k, std::span<void* const>(ptrs, n));
                  },
                  py::arg("kind"),
                  "Append Python's entry: `kind` and its operand objects "
                  "(the queue holds a reference to each until delivery).");
            m.def("combat_effect_post_native",
                  [kind_of](long kind, py::args ops) {
                      dauntless::host::store_offmain::require_main("combat_effect_post_native");
                      const hq::EffectKind k = kind_of(kind);
                      if (ops.size() > hq::EffectEntry::kMaxOperands)
                          throw py::value_error(
                              "combat effect: too many operands");
                      hq::NativeOperand v[hq::EffectEntry::kMaxOperands];
                      size_t n = 0;
                      for (py::handle o : ops) {
                          if (PyFloat_Check(o.ptr()))
                              v[n++] = o.cast<double>();
                          else if (PyLong_Check(o.ptr()))
                              v[n++] = o.cast<std::int64_t>();
                          else  // an object the entry owns (a SPAWN's)
                              v[n++] = hq::OwnedObject{Py_NewRef(o.ptr())};
                      }
                      hq::effect_queue().append_native_span(
                          k, std::span<const hq::NativeOperand>(v, n));
                  },
                  py::arg("kind"),
                  "Test entry: append a KERNEL's entry -- ints are mirror "
                  "handles (-1 None), floats numbers -- as append_native "
                  "does.");
            m.def(
                "combat_apply_hit",
                [](py::object ship, py::object source, std::int64_t source_h,
                   double damage, std::array<double, 3> point,
                   py::object normal, double r_hit, bool damage_hull,
                   bool bypass_shields, py::object shield_point,
                   bool shield_point_is_point, py::object tangent,
                   py::object decal_radius, double decal_dent,
                   bool single_impact, py::object shield_radius,
                   std::int64_t hit_weapon, std::int64_t weapon_hit_type,
                   bool has_instances, std::int64_t player, bool god_mode,
                   bool double_damage, bool npc_shields_off) {
                    namespace cb = dauntless::combat;
                    cb::HitInput in;
                    in.source = source_h;
                    in.damage = damage;
                    in.point = {point[0], point[1], point[2]};
                    damage_point(normal, in.has_normal, in.normal);
                    in.r_hit = r_hit;
                    in.damage_hull = damage_hull;
                    in.bypass_shields = bypass_shields;
                    damage_point(shield_point, in.has_shield_point,
                                 in.shield_point);
                    in.shield_point_is_point = shield_point_is_point;
                    damage_point(tangent, in.has_tangent, in.tangent);
                    in.has_decal_radius = !decal_radius.is_none();
                    if (in.has_decal_radius)
                        in.decal_radius = decal_radius.cast<double>();
                    in.decal_dent = decal_dent;
                    in.single_impact = single_impact;
                    in.has_shield_radius = !shield_radius.is_none();
                    if (in.has_shield_radius)
                        in.shield_radius = shield_radius.cast<double>();
                    in.hit_weapon = hit_weapon;
                    in.weapon_hit_type = weapon_hit_type;
                    in.has_instances = has_instances;
                    cb::DamageContext ctx;
                    ctx.player = player;
                    ctx.god_mode = god_mode;
                    ctx.double_damage = double_damage;
                    ctx.npc_shields_off = npc_shields_off;
                    return py::reinterpret_steal<py::object>(dmg_answer(
                        hit_entry(in, ctx, ship.ptr(), source.ptr())));
                },
                "THE DAMAGE ENTRY: combat.apply_hit's hit on `ship` (the "
                "target object: a debris chunk or a torpedo first, else its "
                "Object row; damage.h), `source` the hit's source object "
                "(its handle `source_h`, -1 None, -2 unnamed), the points as "
                "hit_present_operands spells them, the weapon type as its "
                "two codes, the cheats and the player handle. Under an "
                "applier context (combat_applier_install). True: done; 'no_row': "
                "a target with no row, nothing ran. Raises what the deleted "
                "Python body raised for None, and a RuntimeError when the "
                "native hit cannot answer.");
            m.def(
                "combat_damage_system",
                [](std::int64_t ship, std::int64_t sub, double amount,
                   std::int64_t killer_h, py::object killer) {
                    namespace cb = dauntless::combat;
                    return damage_run(
                        [&](cb::DamageOut& out) {
                            cb::damage_system(cb::mirror(), ship, sub, amount,
                                              killer_h, out);
                        },
                        killer.ptr());
                },
                "Native damage: DamageableObject.DamageSystem(sub, amount, "
                "killer) natively. False: fell back.");
            m.def("combat_effect_codes", [] {
                py::dict d;
                for (const hq::EffectCode& c : hq::effect_codes())
                    d[c.name] = c.value;
                return d;
            }, "The damage kinds' code operands by name "
               "(combat_effect_queue.h; effect_queue.py's constants).");
            m.def("combat_effect_operands", [] {
                py::dict d;
                for (int i = 0;
                     i < static_cast<int>(hq::EffectKind::kCount); ++i) {
                    const auto k = static_cast<hq::EffectKind>(i);
                    if (const char* layout = hq::effect_kind_operands(k))
                        d[hq::effect_kind_name(k)] = layout;
                }
                return d;
            }, "The damage kinds' frozen operand layouts by kind name "
               "(effect_kind_operands; tests/helpers/effect_operands.py OPERANDS "
               "is the tests' copy).");
            m.def("combat_effect_post_typed",
                  [kind_of](long kind, const std::string& types,
                            py::args ops) {
                      dauntless::host::store_offmain::require_main("combat_effect_post_typed");
                      const hq::EffectKind k = kind_of(kind);
                      if (ops.size() > hq::EffectEntry::kMaxOperands ||
                          ops.size() != types.size())
                          throw py::value_error(
                              "combat effect: operands do not fit the types");
                      std::vector<hq::NativeOperand> v;
                      v.reserve(ops.size());
                      for (size_t i = 0; i < ops.size(); ++i) {
                          py::handle o = ops[i];
                          switch (types[i]) {
                          case 'R': v.push_back(o.cast<std::int64_t>()); break;
                          case 'H':
                              if (PyLong_Check(o.ptr()))
                                  v.push_back(o.cast<std::int64_t>());
                              else
                                  v.push_back(hq::OwnedObject{
                                      Py_NewRef(o.ptr())});
                              break;
                          case 'D': v.push_back(o.cast<double>()); break;
                          case 'I':
                              v.push_back(hq::EffectInt{o.cast<std::int64_t>()});
                              break;
                          case 'B':
                              v.push_back(hq::EffectBool{o.cast<bool>()});
                              break;
                          default:
                              throw py::value_error(
                                  "combat effect: unknown operand type");
                          }
                      }
                      std::vector<hq::EffectOperand> check(v.size());
                      for (size_t i = 0; i < v.size(); ++i) {
                          if (std::holds_alternative<std::int64_t>(v[i])) {
                              check[i].handle = std::get<std::int64_t>(v[i]);
                          } else if (std::holds_alternative<double>(v[i])) {
                              check[i].type = hq::EffectOperand::Type::Number;
                          } else if (std::holds_alternative<hq::EffectInt>(v[i])) {
                              check[i].type = hq::EffectOperand::Type::Int;
                          } else if (std::holds_alternative<hq::EffectBool>(v[i])) {
                              check[i].type = hq::EffectOperand::Type::Bool;
                          } else {
                              check[i].type = hq::EffectOperand::Type::Object;
                          }
                      }
                      if (!hq::effect_operands_match(k, check)) {
                          for (const hq::NativeOperand& op : v)
                              if (const auto* h = std::get_if<hq::OwnedObject>(&op))
                                  Py_DECREF(static_cast<PyObject*>(h->object));
                          throw py::value_error(
                              "combat effect: operands do not fit the "
                              "kind's layout");
                      }
                      hq::effect_queue().append_native_span(k, v);
                  },
                  py::arg("kind"), py::arg("types"),
                  "Test entry: append a KERNEL's entry typed by `types`, one "
                  "letter per operand as effect_kind_operands spells them "
                  "(R handle, H object or -1, D double, I int, B bool).");
            m.def("combat_effect_take", [] {
                dauntless::host::store_offmain::require_main("combat_effect_take");
                std::vector<hq::EffectEntry> taken = hq::effect_queue().take();
                // Every object reference moves into the result, even if
                // building it fails part-way (steal each exactly once).
                std::vector<py::object> owned;
                for (const hq::EffectEntry& e : taken)
                    for (int i = 0; i < e.count; ++i)
                        if (e.ops[i].type == hq::EffectOperand::Type::Object)
                            owned.push_back(py::reinterpret_steal<py::object>(
                                static_cast<PyObject*>(e.ops[i].object)));
                py::list out;
                size_t next = 0;
                for (const hq::EffectEntry& e : taken) {
                    py::tuple ops(e.count);
                    for (int i = 0; i < e.count; ++i) {
                        const hq::EffectOperand& o = e.ops[i];
                        switch (o.type) {
                        case hq::EffectOperand::Type::Handle:
                            ops[i] = py::int_(o.handle);
                            break;
                        case hq::EffectOperand::Type::Number:
                            ops[i] = py::float_(o.number);
                            break;
                        case hq::EffectOperand::Type::Object:
                            ops[i] = owned[next++];
                            break;
                        case hq::EffectOperand::Type::Int:
                            ops[i] = py::int_(o.integer);
                            break;
                        case hq::EffectOperand::Type::Bool:
                            ops[i] = py::bool_(o.boolean);
                            break;
                        }
                    }
                    out.append(py::make_tuple(static_cast<int>(e.kind),
                                              e.native, ops));
                }
                return out;
            }, "Every queued entry, in emission order, as (kind, native, "
               "operands); the queue is empty after.");
            m.def("combat_effect_clear",
                  [] {
                      dauntless::host::store_offmain::require_main("combat_effect_clear");
                      hq::effect_queue().clear();
                  },
                  "Drop every entry (native_combat.reset).");
            m.def("combat_effect_size",
                  [] { return hq::effect_queue().size(); });
        }
}

}  // namespace effect_queue_bindings
