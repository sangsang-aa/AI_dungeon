using System;
using System.Collections.Generic;
using Dungeonator;
using System.Reflection;
using HarmonyLib;
using UnityEngine;

namespace EtgGym
{
    // ADR-221: reads the engine's own wall colliders. The engine builds one tile per dungeon
    // cell on the "Collision Layer" tilemap and the player collides with those boxes, so the
    // boxes do not line up with cell borders. PhysicsEngine.GetTile is private; it is called
    // by reflection so the boxes match the physics instead of being re-derived here.
    internal static class TerrainProbeEngine
    {
        private static MethodInfo _getTile;

        internal static void Collect(object room, IntVector2 basePos, IntVector2 dims,
            List<Vector4> boxes, List<IntVector2> pits)
        {
            GameManager gm = GameManager.Instance;
            if (gm == null || gm.Dungeon == null || gm.Dungeon.data == null)
                throw new InvalidOperationException("no dungeon data");
            DungeonData data = gm.Dungeon.data;
            PhysicsEngine engine = PhysicsEngine.Instance;
            tk2dTileMap map = engine != null ? engine.TileMap : null;
            if (map == null) throw new InvalidOperationException("no physics tilemap");
            int layer = BraveUtility.GetTileMapLayerByName(TerrainProbe.LayerName, map);
            if (_getTile == null)
                _getTile = AccessTools.Method(typeof(PhysicsEngine), "GetTile", new[]
                {
                    typeof(int), typeof(int), typeof(tk2dTileMap), typeof(int), typeof(string), typeof(DungeonData)
                });
            if (_getTile == null) throw new InvalidOperationException("PhysicsEngine.GetTile not found");
            // Every cell is queried, not only wall cells: the engine attaches extra boxes to
            // floor cells that sit under a top wall. GetTile and isPit handle out-of-range cells.
            for (int x = -TerrainProbe.Margin; x < dims.x + TerrainProbe.Margin; ++x)
            {
                for (int y = -TerrainProbe.Margin; y < dims.y + TerrainProbe.Margin; ++y)
                {
                    int wx = basePos.x + x, wy = basePos.y + y;
                    if (data.isPit(wx, wy)) pits.Add(new IntVector2(x, y));
                    PhysicsEngine.Tile tile = _getTile.Invoke(engine, new object[]
                    {
                        wx, wy, map, layer, TerrainProbe.LayerName, data
                    }) as PhysicsEngine.Tile;
                    if (tile == null || tile.PixelColliders == null) continue;
                    foreach (PixelCollider box in tile.PixelColliders)
                    {
                        if (!TerrainProbe.Blocks(box)) continue;
                        boxes.Add(new Vector4(box.UnitBottomLeft.x - basePos.x, box.UnitBottomLeft.y - basePos.y,
                            box.UnitDimensions.x, box.UnitDimensions.y));
                    }
                }
            }
        }
    }
}
