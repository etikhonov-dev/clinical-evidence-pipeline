# Synthetic CT and SEG regression contract v1

Freeze the recipe and hand calculations before extraction. No patient data.
Render native little-endian single-frame CT and one binary multi-frame SEG.
Inputs use millimetres, zero-based CT indices and rectangles
[segment, plane, row start, column start, row stop, column stop] with exclusive stops.
Use axial planes at the given positions or rotate the whole stack with column
direction (0,0.8,0.6) and normal (0,-0.6,0.8). Reverse both input orders
together with each frame's pixel data. Change nominal thickness only in I04.
Move the last rectangle up one row in I05. Duplicate the last frame in I07.
Rotate the SEG axes relative to CT in I08. Keep all other inputs fixed.

Score lesions as [segment number, nonempty planes, foreground voxels, mL].
Each voxel occupies 1.5 × 0.5 × 4 = 3 cubic millimetres. Two 2 × 2 squares
give 8 voxels and one 2 × 3 rectangle gives 6. Exclude the liver mask.
I05 shares one voxel on plane 1, giving 13 distinct voxels. Count coordinates
covered by at least two tumors once. Require exact integers and absolute
volume error at most 1e-12 mL. A review has a fixed reason and no measurement.

All privacy cases start with synthetic names, dates, linked UIDs and a 5-row
ID7 glyph in the reserved top band of each CT. I10 adds private and nested
identifiers, an overlay and an icon. Use the same trusted +7 day demo policy.
Reopen every output. Require no original identifiers, consistent new links,
preserved class and transfer syntax, blank band even without OCR, identical
remaining pixels and masks, and unchanged geometry and measurements.
I13 extends the mask through row 10 inclusive. I14 puts the original patient
name back after serialization. Both must block the whole study.

Run every prediction before loading answers. Keep case IDs and answers out
of extraction and sanitization. These developer-visible cases measure regression
behavior only. A new contract requires a new version.
