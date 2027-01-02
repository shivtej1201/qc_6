-- Size every table's columns by their content, so tables use the page width (pandoc leaves short pipe tables narrow).
local function len(cell) return #pandoc.utils.stringify(cell.contents) end
function Table(t)
  local n = #t.colspecs
  local w = {}
  for i = 1, n do w[i] = 4 end
  local function scan(rows)
    for _, row in ipairs(rows) do
      for i, cell in ipairs(row.cells) do if i <= n then w[i] = math.max(w[i], math.min(len(cell), 60)) end end
    end
  end
  scan(t.head.rows)
  for _, body in ipairs(t.bodies) do scan(body.body) end
  local total = 0
  for i = 1, n do total = total + w[i] end
  for i = 1, n do t.colspecs[i] = {t.colspecs[i][1], w[i] / total} end
  return t
end
