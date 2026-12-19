import axios from 'axios'

export async function downloadArchive(pipeline, item, file) {
  const url = '/api/pipelines/' + encodeURIComponent(pipeline) + '/artifacts/' + item.id + '/download'
  const { data } = await axios.get(url, { params: { file }, responseType: 'blob', timeout: 300000 })
  const a = document.createElement('a')
  a.href = URL.createObjectURL(data)
  const split = item.platform && (item.outputs || item.matrix)
  const prefix = split ? [item.project, item.version, item.platform] : [item.project]
  a.download = file?.split('/').at(-1) || [...prefix, item.id.slice(0, 12)].filter(Boolean).join('-') + '.tar'
  a.click()
  setTimeout(() => URL.revokeObjectURL(a.href), 30000)
}
