export function Cover({ id }: {id: number}) {
  const style = (id - 1) % 4
  return <svg aria-hidden="true" className="book-cover" viewBox="0 0 60 74" fill="none">
    <rect width="60" height="74" fill={['#c8dbc0','#f5d4b1','#ccddeb','#e2d6ea'][style]}/>
    {style === 0 ? <>
      <circle cx="40" cy="21" r="10" fill="#fdf1c2"/>
      <path d="M0 49 14 31 29 42 40 34 60 48V74H0" fill="#7ea78a"/>
      <path d="M0 55 19 42 36 51 60 30V74H0" fill="#467e69"/>
      <path d="m0 46 30 13 30-8v23H0" fill="#275544"/>
      <path d="m18 19 4 2 3-4m2-4 3 1 2-3" stroke="#41634a" strokeWidth="1.2"/>
      <path d="M60 56Q36 54 30 74H10Q32 54 60 56" fill="#c2dfc8"/>
    </> : style === 1 ? <>
      <circle cx="28" cy="27" r="16" fill="#e28354"/>
      <circle cx="43" cy="34" r="13" fill="#f9c457"/>
      <path d="M16 65V34a15 15 0 0 1 30 0v31" fill="#a9462a" opacity=".65"/>
      <path d="M24 65V39a13 13 0 0 1 26 0v26" fill="#fff1c8"/>
      <path d="M33 65V43a10 10 0 0 1 20 0v22" fill="#bb593c"/>
    </> : style === 2 ? <>
      <path d="M12 61h48v13H12zm5-5V40h9v16zm13 0V30h9v26zm13 0V20h9v36z" fill="#577fa9"/>
      <path d="m11 35 15-14 7 2 13-13m-10 0h10v10" stroke="#f7fbf8" strokeWidth="2"/>
      <path d="m7 73 53-36v36" fill="#2d567d" opacity=".66"/>
    </> : <>
      <circle cx="32" cy="37" r="20" stroke="#9879ac" strokeWidth="6"/>
      <path d="m25 11 20 27-20 27Z" fill="#805e91"/>
    </>}
    <path d="M4 0V74" stroke="black" opacity=".09" strokeWidth="3"/>
    <path d="M6 0V74" stroke="white" opacity=".4"/>
  </svg>
}
