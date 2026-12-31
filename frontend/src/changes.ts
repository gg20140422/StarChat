// Compare Markdown as plain text. Match lines first, then words inside changed
// blocks. All blocks share one budget to bound time and temporary memory.
export type Part={text:string,changed:boolean}
export type Changes={sides:[Part[],Part[]],coarse:boolean}

export function changes(before:string,after:string):Changes {
  const sides:[Part[],Part[]]=[[],[]]
  let budget=1_200_000,coarse=false
  let segmenter:Intl.Segmenter|undefined
  function push(side:0|1,text:string,changed:boolean){
    if(!text)return
    const last=sides[side].at(-1)
    if(last&&last.changed===changed)last.text+=text
    else sides[side].push({text,changed})
  }
  function words(s:string){
    if(!Intl.Segmenter)return Array.from(s)
    segmenter??=new Intl.Segmenter('zh-CN',{granularity:'word'})
    return Array.from(segmenter.segment(s),t=>t.segment)
  }
  function align(a:string[],b:string[],lines:boolean){
    const same=(s:string)=>{push(0,s,false);push(1,s,false)}
    function edit(x:string,y:string){
      if(lines&&x&&y&&x.length+y.length<12000&&budget>0){
        align(words(x),words(y),false)
      }else{
        if(lines&&x&&y)coarse=true
        push(0,x,true);push(1,y,true)
      }
    }
    let i=0,j=0,m=a.length,n=b.length
    while(i<m&&j<n&&a[i]===b[j]){i++;j++}
    same(a.slice(0,i).join(''))
    while(i<m&&j<n&&a[m-1]===b[n-1]){m--;n--}
    const width=n-j+1, cells=width*(m-i+1)
    if(i===m||j===n||cells>budget){
      if(cells>budget&&i!==m&&j!==n)coarse=true
      edit(a.slice(i,m).join(''),b.slice(j,n).join(''))
    }else{
      budget-=cells
      // Longest common subsequence, with the final row/column set to zero.
      const lengths=new Uint16Array(cells)
      const index=(x:number,y:number)=>(x-i)*width+y-j
      for(let x=m-1;x>=i;x--)for(let y=n-1;y>=j;y--){
        const p=index(x,y)
        lengths[p]=a[x]===b[y]?1+lengths[p+width+1]:Math.max(lengths[p+width],lengths[p+1])
      }
      let x=i,y=j,startA=i,startB=j
      while(x<m&&y<n){
        if(a[x]===b[y]){
          if(startA<x||startB<y)edit(a.slice(startA,x).join(''),b.slice(startB,y).join(''))
          same(a[x]);x++;y++;startA=x;startB=y
        }else{
          const p=index(x,y)
          if(lengths[p+width]>=lengths[p+1])x++
          else y++
        }
      }
      edit(a.slice(startA,m).join(''),b.slice(startB,n).join(''))
    }
    same(a.slice(m).join(''))
  }
  const lines=(s:string)=>s.match(/[^\n]*\n|[^\n]+$/g)||[]
  align(lines(before),lines(after),true)
  return {sides,coarse}
}
